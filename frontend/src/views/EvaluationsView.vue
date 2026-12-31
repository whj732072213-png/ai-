<template>
  <div class="page eval-page">
    <div class="eval-header">
      <div><h2>AI 评测中心</h2><p class="muted">检查需求、测试点和用例，核对问题后再复测。</p></div>
      <div class="toolbar"><ProjectFilter  :model-value="projectId" @update:model-value="onProjectRequested" default-scope="all" @ready="onProjectsReady" @load-error="scopeUnavailable = true" /><el-button v-if="activeTab !== 'overview' || resumeRun" :disabled="initialLoading" type="primary" @click="openCreate">开始一次评测</el-button></div>
    </div>
    <el-alert v-if="pageError" :title="pageError" type="error" :closable="false" show-icon><el-button link @click="refreshScope">重新加载</el-button></el-alert>
    <p v-if="scopeUnavailable" role="status">尚未确认项目范围，重试后再查看评测记录。</p>
    <el-skeleton v-else-if="initialLoading" :rows="6" animated aria-label="正在加载评测范围" />
    <el-tabs v-show="!initialLoading" v-model="activeTab" :before-leave="beforeTabLeave">
      <el-tab-pane v-for="tab in ['overview','tasks']" :key="tab" :label="tab === 'overview' ? '开始与概览' : '评测记录'" :name="tab">
        <template v-if="tab === activeTab">
          <template v-if="tab === 'overview'">
            <EvaluationStart v-if="!overviewRuns.length && !pageError && !overviewLoading" :key="projectId || 0"
              class="welcome" :project="projectId" @start="openForTarget" @prepare="goToAssets" />
            <div v-else-if="overviewRuns.length" class="welcome resume">
              <div>
                <h3 v-if="resumeRun">继续复核 · {{ work?.pending ?? pendingOverview[resumeRun.id] }} 条待处理</h3>
                <h3 v-else>检查最新产出</h3>
                <p v-if="resumeRun">
                  <strong v-if="work && work.reports > 1">共 {{ work.reports }} 份报告，当前这份还有 {{ work.remaining }} 条</strong>
                  <strong v-else-if="!work">仅统计最近 5 次</strong>
                  <br v-if="!work || work.reports > 1">
                  报告 {{ resumeRun.id }} · {{ projectNameOf(resumeRun.project_id, projects) }} · {{ formatGeneratedName(resumeRun.name, resumeRun.source_ref) }}
                </p>
                <p v-else>从需求、测试点或用例中选取样本，检查内容是否完整、可核实。</p>
              </div>
              <el-button v-if="resumeRun" type="primary" :disabled="overviewLoading || reportLoading" @click="openPending(resumeRun)">继续复核</el-button>
              <el-button v-else type="primary" @click="openCreate">开始规则检查</el-button>
            </div>
            <div v-if="overviewRuns.length" class="bar">
              <strong>最近评测</strong>
              <span class="muted">历史共 {{ overviewRunsTotal }} 次 · 累计检查 {{ overviewTotalSamples }} 条样本</span>
              <el-button v-if="resumeRun || overviewRunsTotal > overviewRuns.length" link type="primary" @click="showHistory(true)">全部待办</el-button>
              <el-button link type="primary" @click="showHistory(false)">全部记录</el-button>
              <el-button link :loading="overviewLoading" @click="loadOverview">刷新</el-button>
            </div>
          </template>
          <div v-else class="bar filters">
            <el-input v-model="runSearch" clearable placeholder="搜索任务名称或直接输入编号" aria-label="搜索任务" />
            <el-select v-model="runStatus" clearable placeholder="全部状态">
              <el-option v-for="value in evaluationStatuses" :key="value" :value="value" :label="statusLabel(value)" />
            </el-select>
            <el-select v-model="runSource" clearable placeholder="全部来源">
              <el-option v-for="value in evaluationSources" :key="value" :value="value" :label="sourceLabel(value)" />
            </el-select>
            <el-checkbox v-model="pendingOnly">只看待处理</el-checkbox>
            <el-button :loading="loading" @click="loadRuns">刷新</el-button>
            <el-button v-if="runFilters" link type="primary" @click="resetRunFilters">清除筛选</el-button>
          </div>
          <div v-loading="tab === 'overview' ? overviewLoading : loading" v-if="tab === 'tasks' || overviewRuns.length" class="history">
            <div v-if="visibleRuns.length" class="record heading">
              <span>任务与项目</span><span>来源</span><span>计划样本</span><span>执行状态</span><span>人工复核</span><span>操作</span>
            </div>
            <article v-for="row in visibleRuns" :key="row.id" class="record">
              <div>
                <button type="button" class="text-title" @click="openRun(row)">{{ formatGeneratedName(row.name, row.source_ref) }} <span class="record-no">报告 {{ row.id }}</span></button>
                <div class="meta">{{ projectNameOf(row.project_id, projects) }} · {{ targetTypeLabel(row.target_type) }}<span v-if="row.created_at && !formatGeneratedName(row.name).endsWith(formatDateTime(row.created_at))"> · {{ formatDateTime(row.created_at) }}</span></div>
              </div>
              <span>{{ sourceScope(row) }}</span>
              <span>{{ row.total_samples ?? '—' }} 条<span v-if="row.scope_truncated" class="warning"> · 部分</span></span>
              <span><el-tag size="small" :type="statusTagType(row.status)">{{ statusLabel(row.status) }}</el-tag>
                <span v-if="row.status === 'running'"> {{ row.progress ?? 0 }}%</span>
              </span>
              <span class="record-actions">
                <el-button v-if="pendingFor(row)" link type="primary" @click="openPending(row)">待处理 {{ pendingFor(row) }}</el-button>
                <el-button v-if="basisFor(row)" link type="primary" @click="openBasisReview(row)">核实依据 {{ basisFor(row) }} 条</el-button>
                <span v-if="!pendingFor(row) && !basisFor(row)" class="meta">{{ row.status === 'completed' && pendingFor(row) === 0 ? '无待处理' : '—' }}</span>
              </span>
              <el-button v-if="row.status === 'pending'" link type="primary" :loading="executingId === row.id" @click="executeAndOpen(row)">执行评测</el-button>
              <el-button v-else link type="primary" @click="openRun(row)">{{ row.status === "running" ? "查看进度" : "查看报告" }}</el-button>
            </article>
            <el-empty v-if="!visibleRuns.length && !loading && !pageError" :description="runFilters ? '没有匹配这组条件的任务' : '这里还没有评测记录'" :image-size="64">
              <el-button v-if="runFilters" @click="resetRunFilters">清除筛选</el-button>
            </el-empty>
          </div>
          <el-pagination v-if="tab === 'tasks' && runsListTotal" v-model:current-page="runsPage" v-model:page-size="runsSize"
            :total="runsListTotal" :page-sizes="[20, 50, 100]" :layout="narrow ? 'prev,pager,next' : 'total, sizes, prev, pager, next'"
            :pager-count="5" size="small" style="margin-top:12px;justify-content:flex-end"
            @size-change="runsPage = 1" />
          <details v-if="tab === 'overview'" class="snapshot">
            <summary>哪些问题适合在这里查？</summary>
            <p>规则可以发现缺少步骤、预期含糊、需求引用无效或接口契约不一致。检查通过不保证实际业务正确。</p>
            <p>想看改动有没有解决问题，在原报告里点「用当前产出复测」。想长期保留标准样本，在「参考基准」保存已审核的用例。</p>
          </details>
        </template>
      </el-tab-pane>

      <el-tab-pane label="参考基准" name="datasets">
        <div class="toolbar">

          <span class="muted">保存审核通过的用例，之后可对照当前版本的步骤、预期和断言。</span>
          <el-button type="primary" @click="openCreateDataset">创建金标数据集</el-button>
          <el-button @click="loadDatasets">刷新</el-button>
        </div>
        <el-table class="eval-list" :show-header="!narrow" :data="datasets" v-loading="datasetsLoading" size="small">
          <template v-if="!narrow">
            <el-table-column v-if="!projectId" label="项目" min-width="150"><template #default="{ row }">{{ projectNameOf(row.project_id, projects) }}</template></el-table-column>
            <el-table-column prop="id" label="编号" width="64" />
            <el-table-column label="名称" min-width="180" show-overflow-tooltip>
              <template #default="{ row }">{{ formatGeneratedName(row.name) }}</template>
            </el-table-column>
            <el-table-column label="类型" width="90">
              <template #default="{ row }">{{ targetTypeLabel(row.target_type) }}</template>
            </el-table-column>
            <el-table-column label="可对照 / 基准总数" min-width="172">
              <template #default="{row}">
                <strong :class="{ 'coverage-warning': !!row.availability_note }">{{ row.matched_count ?? "—" }} / {{ row.sample_count }}</strong>
                <div v-if="row.availability_note" class="coverage-note">{{ row.availability_note }}</div>
              </template>
            </el-table-column>
          </template>
          <el-table-column :label="narrow ? '参考基准' : '操作'" :fixed="!narrow && 'right'" :width="narrow ? undefined : 154">
            <template #default="{ row }">
              <div v-if="narrow" class="eval-row">
                <div class="eval-row__title">
                  <strong>{{ formatGeneratedName(row.name) }} <span>基准 {{ row.id }}</span></strong>
                  <el-tag size="small" type="info">{{ targetTypeLabel(row.target_type) }}</el-tag>
                </div>
                <div class="eval-row__fields">
                  <span v-if="!projectId">{{ projectNameOf(row.project_id, projects) }}</span>
                  <span>{{ row.matched_count ?? "—" }} / {{ row.sample_count }} 条可对照</span>
                  <span v-if="row.availability_note" class="coverage-warning">{{ row.availability_note }}</span>
                </div>
              </div>
              <el-button link type="primary" @click="openDataset(row)">查看快照</el-button>
              <el-button v-if="row.project_id" link type="primary" :disabled="row.matched_count === 0" @click="startComparison(row)">发起对照</el-button>
            </template>
          </el-table-column>
          <template #empty>
            <el-empty
              description="暂无金标数据集：点上方「创建金标数据集」，将已通过用例存为参考快照"
              :image-size="70"
            />
          </template>
        </el-table>
      </el-tab-pane>

      <el-tab-pane v-if="currentRun || activeTab === 'report'" label="报告详情" name="report">
        <el-alert v-if="reportError && currentRun" :title="reportError" type="error" :closable="false" show-icon />
        <template v-if="currentRun">
          <div class="bar">
            <el-button v-if="backToRecheck" link type="primary" @click="router.back()">返回复测报告 {{ backToRecheck }}</el-button>
            <el-button v-else link type="primary" @click="activeTab = reportOrigin">{{ reportOrigin === 'sampling' ? '返回抽检与回归' : '返回评测记录' }}</el-button>
            <span class="muted">{{ projectNameOf(currentRun.project_id, projects) }} · {{ formatDateTime(currentRun.created_at) }}</span>
            <el-button :loading="reportLoading" @click="reloadReport">刷新报告</el-button>
            <el-button v-if="invalidReference" type="primary" @click="activeTab = 'datasets'">重新选择参考基准</el-button>
            <el-button v-else-if="currentRun.status === 'pending'" type="primary" :loading="executingId === currentRun.id" @click="executeAndOpen(currentRun)">执行评测</el-button>
            <el-button v-else-if="currentRun.status !== 'running' && currentRun.total_samples" :loading="rechecking" @click="recheckCurrentRun">用当前产出复测</el-button>
          </div>
          <section class="report-summary">
            <div class="report-summary__title">
              <strong class="report-summary__name">{{ formatGeneratedName(currentRun.name, currentRun.source_ref) }} <span class="record-no">报告 {{ currentRun.id }}</span></strong>
              <el-tag size="small" :type="statusTagType(currentRun.status)">{{ statusLabel(currentRun.status) }}</el-tag>
            </div>
            <div class="scope-line">
              <span>{{ targetTypeLabel(currentRun.target_type) }} · {{ sourceScope(currentRun) }}</span>
              <span>{{ reportScope.truncated || currentRun.source_type === 'dataset' ? '匹配候选' : '计划检查' }} <b>{{ reportScope.matched }}</b></span>
              <span>实际评测 <b>{{ reportScope.evaluated }}</b></span>
              <span v-if="currentRun.status === 'running'">进度 {{ currentRun.progress }}%</span>
              <span v-if="currentRun.config_snapshot.dataset_scope && !invalidReference">基准 {{ currentRun.config_snapshot.dataset_scope.dataset_samples }} 条 · 未匹配 {{ currentRun.config_snapshot.dataset_scope.unmatched.length }} 条</span>
            </div>
            <el-alert v-if="currentRun.config_snapshot.dataset_scope?.unmatched?.length" type="warning" :closable="false"
              title="部分原用例不可用，未纳入本次对照。" >
              <details v-if="currentRun.config_snapshot.dataset_scope.unmatched_labels?.length">
                <summary>查看未纳入的原用例</summary>
                {{ currentRun.config_snapshot.dataset_scope.unmatched_labels.join('、').replace(/ #(?=\d)/g, ' ') }}
              </details>
            </el-alert>
            <el-alert
              v-if="qualityConclusion"
              :type="qualityConclusion.severity === 'error' ? 'error' : qualityConclusion.severity === 'warning' ? 'warning' : qualityConclusion.severity === 'success' ? 'success' : 'info'"
              :closable="false"
              show-icon
              :title="`自动检查 · ${qualityConclusion.label}`"
              :description="qualityConclusion.text"
              style="margin-top: 10px"
            />
            <el-alert
              v-if="reportScope.truncated"
              type="warning"
              :closable="false"
              show-icon
              :title="`评测范围被截断：匹配到 ${reportScope.matched} 条候选，按上限 ${reportScope.limit} 实际评测 ${reportScope.evaluated} 条；未被评测的部分不在本报告结论内`"
              style="margin-top: 10px"
            />
            <el-alert
              v-if="degradedMessage"
              type="warning"
              :closable="false"
              show-icon
              :title="degradedMessage"
              style="margin-top: 10px"
            />
            <el-alert
              v-if="currentRun.error_message"
              type="error"
              :closable="false"
              show-icon
              :title="`执行错误：${currentRun.error_message}`"
              style="margin-top: 10px"
            />
          </section>

          <section v-if="comparison" class="comparison-panel">
            <div class="toolbar"><strong>与原报告 {{ comparison.baseline_run_id }} 比较</strong><el-button link @click="openBaseline">查看原报告</el-button></div>
            <p>{{ comparison.note }}</p>
            <template v-if="comparison.comparable">
              <p><strong>修改内容 {{ editedSampleCount }} 条</strong> · 问题减少 {{ comparison.improved }} 条 · 新增问题 {{ comparison.regressed }} 条 · 有增有减 {{ comparison.mixed }} 条 · 规则结果不变 {{ comparison.unchanged }} 条<span v-if="comparison.not_comparable"> · 不可比较 {{ comparison.not_comparable }} 条</span></p>
              <p v-if="comparison.context_changed" class="muted">本次检查依据或关联信息有变化，请结合下方证据核实。</p>
              <el-collapse v-model="changePanels"><el-collapse-item name="changes" title="逐条查看变化">
                <el-checkbox v-if="fullyUnchanged" v-model="showUnchanged">也显示内容和结果都没变的样本（{{ fullyUnchanged }}）</el-checkbox>
                <el-table v-if="!narrow" :data="comparisonRows" max-height="370" empty-text="本次没有变化，可勾选上方选项查看全部样本。" size="small">
                  <el-table-column label="样本" min-width="160"><template #default="{row}">
                    <button type="button" class="text-title change-link" @click="openComparison(row.sample_id)">{{ row.title }}</button>
                    <div class="meta">{{ targetRefLabel(row.target_ref) }} · 样本 {{ row.sample_id }}</div>
                  </template></el-table-column>
                  <el-table-column label="内容" width="92"><template #default="{row}">
                    <el-tag v-if="row.content_changed" size="small" type="primary">已修改</el-tag><span v-else class="muted">未修改</span>
                  </template></el-table-column>
                  <el-table-column label="规则结果" width="100"><template #default="{row}">{{ comparisonLabel(row.change) }}</template></el-table-column>
                  <el-table-column label="不再出现的问题" min-width="160"><template #default="{row}">{{ row.resolved_issues.map(issueCodeLabel).join('、') || '—' }}</template></el-table-column>
                  <el-table-column label="新增问题" min-width="140"><template #default="{row}">{{ row.new_issues.map(issueCodeLabel).join('、') || '—' }}</template></el-table-column>
                </el-table>
              <template v-else>
                <p v-if="!comparisonRows.length">本次没有变化，可勾选上方选项查看全部样本。</p>
                <div v-for="row in comparisonRows" :key="row.sample_id" class="compact-detail">
                  <button type="button" class="text-title change-link" @click="openComparison(row.sample_id)">{{ row.title }}</button>
                  <div class="meta">{{ targetRefLabel(row.target_ref) }} · 样本 {{ row.sample_id }}</div>
                  <p>{{ row.content_changed ? "内容已修改" : "内容未修改" }} · 规则{{ comparisonLabel(row.change) }}</p>
                  <p v-if="row.resolved_issues.length">不再出现 · {{ issueText(row.resolved_issues) }}</p>
                  <p v-if="row.new_issues.length">新增 · {{ issueText(row.new_issues) }}</p>
                </div>
              </template>
              </el-collapse-item></el-collapse>
            </template>
          </section>
          <template v-if="currentRun.status !== 'pending' && (currentRun.status !== 'running' || reportScope.evaluated)">
          <section class="review-summary">
            <div class="bar">
              <strong>人工复核</strong>
              <span class="muted">已复核 {{ reviewSummary.reviewed }} 条 · 确认问题 {{ reviewSummary.confirmed_issues }} 条 · 确认无问题 {{ reviewSummary.confirmed_clean }} 条<span v-if="reviewSummary.needs_info"> · 信息不足 {{ reviewSummary.needs_info }} 条</span></span>
              <el-button v-if="reviewSummary.pending" type="primary" :loading="!!sampleOpeningId" @click="startReview()">开始复核 {{ reviewSummary.pending }} 条</el-button>
              <el-button v-if="unknownToReview" :type="reviewSummary.pending ? 'default' : 'primary'" :loading="!!sampleOpeningId" @click="startReview('unknown')">核实依据 {{ unknownToReview }} 条</el-button>
            </div>
            <span v-if="currentRun.source_type === 'sampling' && reviewSummary.pending" class="muted">本周抽检需逐条人工复核。规则通过的样本也会保留在待处理中。</span>
            <div class="bar choices">
              <el-button v-for="opt in reviewChoices" :key="opt.value" size="small"
                :type="reviewFilter === opt.value && (opt.value || !hasSampleFilters) ? 'primary' : 'default'" @click="selectReviewFilter(opt.value)">{{ opt.label }}</el-button>
            </div>
            <div v-if="basisOptions.length" class="issue-list basis">
              <span class="muted">用例依据</span>
              <el-button v-for="item in basisOptions" :key="item.key" size="small" :type="basisFilter===item.key ? 'primary':'default'"
                @click="selectBasis(item.key)">{{ reasoningLabel(item.key) }} {{ item.count }}</el-button>
              <span class="meta">{{ basisFilter === 'unknown' && reviewFilter === 'unreviewed' ? '只看尚未复核的依据不足项' : '来源标注与规则结果分别记录' }}</span>
            </div>
            <div v-if="issueRows.length" class="issue-list">
              <span class="muted">按问题查看</span>
              <el-button v-for="row in issueRows" :key="row.code" size="small" :type="issueFilter === row.code ? 'primary' : 'default'"
                @click="selectIssue(row.code)">{{ row.label }}<span class="issue-tag__count">{{ row.count }}</span></el-button>
            </div>
          </section>
          <div class="bar filters">
            <el-input v-model="sampleSearch" :placeholder="sampleSearchHint" aria-label="搜索样本" clearable />
            <el-select v-if="!invalidReference" v-model="sampleFilter" placeholder="自动检查结果" clearable>
              <el-option v-for="value in ['passed','needs_review','failed','skipped']" :key="value" :label="sampleStatusLabel(value)" :value="value" />
            </el-select>
            <span class="muted" role="status">{{ samplesLoading ? '正在查询…' : sampleError ? '查询失败' : '共 ' + sampleTotal + ' 条' }}</span>
            <el-button v-if="hasSampleFilters && sampleTotal && !samplesLoading && !sampleError" size="small" :loading="!!sampleOpeningId" @click="reviewMatches">从首条开始看</el-button>
            <el-button v-if="hasSampleFilters" link type="primary" @click="clearSampleFilters">清除筛选</el-button>
          </div>
          <el-alert v-if="sampleError" type="error" :title="sampleError" show-icon :closable="false">
            <el-button link type="primary" :loading="samplesLoading" @click="loadSamples">重新加载样本</el-button>
          </el-alert>
          <el-table v-else class="eval-list" :show-header="!narrow" :data="samples" size="small" v-loading="samplesLoading">
            <template v-if="!narrow">
              <el-table-column prop="id" label="样本号" width="80" />
              <el-table-column :label="sampleTitleLabel" min-width="220" show-overflow-tooltip>
                <template #default="{ row }">
                  <button type="button" class="text-title" @click="openSample(row)">{{ sampleDisplayTitle(row) }}</button>
                  <div class="meta">
                    <span v-if="row.target_ref && !isBlind(row)">{{ targetRefLabel(row.target_ref) }}</span>
                    <span class="number-match">{{ sampleNumberMatch(sampleQuery, row.id, row.target_ref) }}</span>
                  </div>
                </template>
              </el-table-column>
              <el-table-column label="自动检查" width="96">
                <template #default="{ row }">
                  <span v-if="isBlind(row)" class="meta">先看原文</span>
                  <el-tag v-else-if="invalidReference" type="danger" size="small">结论不可用</el-tag>
                  <el-tag v-else size="small" :type="sampleStatusType(row.overall_status)">{{ sampleStatusLabel(row.overall_status) }}</el-tag>
                </template>
              </el-table-column>
              <el-table-column label="问题与复核备注" min-width="220">
                <template #default="{ row }"><template v-if="isBlind(row)">揭晓后显示</template><template v-else>{{ row.issue_codes?.length || !reviewNote(row) ? issueText(row.issue_codes) : "" }}<span v-if="row.judge_results?.findings?.length" class="ai-signal"> · AI 建议核实 {{ row.judge_results.findings.length }} 条</span><span v-if="row.judge_results?.status === 'invalid_evidence'"> · AI 证据不足</span>
                  <div v-if="reviewNote(row)" class="review-note">{{ reviewNote(row) }}</div>
                </template></template>
              </el-table-column>
              <el-table-column label="人工复核" width="122">
                <template #default="{ row }">{{ row.human_review_status ? humanReviewStatusLabel(row.human_review_status) : "未复核" }}</template>
              </el-table-column>
            </template>
            <el-table-column :label="narrow ? '样本与复核' : '操作'" :fixed="!narrow && 'right'" :width="narrow ? undefined : 78">
              <template #default="{ row }">
                <div v-if="narrow" class="eval-row">
                  <div class="eval-row__title">
                    <strong>{{ sampleDisplayTitle(row) }} <span>样本 {{ row.id }}</span></strong>
                    <span v-if="row.target_ref && !isBlind(row)" class="meta">{{ targetRefLabel(row.target_ref) }}</span>
                    <span v-if="sampleQuery" class="number-match">{{ sampleNumberMatch(sampleQuery, row.id, row.target_ref) }}</span>
                    <el-tag v-if="invalidReference" type="danger" size="small">结论不可用</el-tag>
                    <el-tag v-else-if="!isBlind(row)" size="small" :type="sampleStatusType(row.overall_status)">自动检查 · {{ sampleStatusLabel(row.overall_status) }}</el-tag>
                  </div>
                  <div class="eval-row__fields">
                    <span v-if="!isBlind(row) && (row.issue_codes?.length || row.judge_results?.findings?.length || row.judge_results?.status === 'invalid_evidence')">{{ row.issue_codes?.length ? issueText(row.issue_codes) : "" }}<span v-if="row.judge_results?.findings?.length" class="ai-signal"> · AI 建议核实 {{ row.judge_results.findings.length }} 条</span><span v-if="row.judge_results?.status === 'invalid_evidence'"> · AI 证据不足</span></span>
                    <span>{{ row.human_review_status ? humanReviewStatusLabel(row.human_review_status) : "尚未人工复核" }}</span>
                    <span v-if="reviewNote(row)" class="review-note">{{ reviewNote(row) }}</span>
                  </div>
                </div>
                <el-button link type="primary" :loading="sampleOpeningId === row.id" @click="openSample(row)">详情</el-button>
              </template>
            </el-table-column>
            <template #empty>
              <span v-if="samplesLoading" role="status">正在读取当前报告的样本</span>
              <el-empty v-else :description="emptySampleMessage" :image-size="60">
                <el-button v-if="reviewSummary.needs_info && reviewFilter === 'unreviewed' && basisFilter === 'unknown' && !unknownToReview" type="primary" @click="showNeedsInfo">
                  查看待补信息 {{ reviewSummary.needs_info }} 条
                </el-button>
                <el-button v-if="reviewFilter || sampleSearch || sampleFilter || issueFilter || basisFilter" @click="clearSampleFilters">查看全部样本</el-button>
              </el-empty>
            </template>
          </el-table>
          <el-pagination
            v-if="sampleTotal > sampleSize"
            v-model:current-page="samplePage"
            v-model:page-size="sampleSize"
            :total="sampleTotal"
            :layout="narrow ? 'prev,pager,next' : 'prev,pager,next,total'"
            :pager-count="5"
            style="margin-top: 8px; justify-content: flex-end"
            @current-change="loadSamples"
            @size-change="loadSamples"
          />
          </template>
          <el-collapse class="report-advanced"><el-collapse-item title="检查指标与详细口径（按需展开）" name="metrics">
          <p>检查时的原始审核状态　{{ assetStatusText }}。原始审核与本报告中的复核分别记录。</p>
          <h4 class="section-title">指标明细</h4>
          <div v-if="narrow">
            <div v-for="row in metricRows" :key="row.label" class="compact-detail">
              <strong>{{ row.label }}</strong> · 通过或命中 {{ row.numerator }} / {{ row.denominator }}
              <p>{{ row.text }}</p>
            </div>
          </div>
          <el-table v-else :data="metricRows" size="small">
            <el-table-column prop="label" label="指标" width="200" />
            <el-table-column prop="numerator" label="通过/命中" width="100" />
            <el-table-column prop="denominator" label="参与样本" width="100" />
            <el-table-column label="结果" min-width="160">
              <template #default="{ row }">{{ row.text }}</template>
            </el-table-column>
          </el-table>

          <h4 v-if="currentRun.config_snapshot.judge?.enabled" class="section-title">评审器校准</h4>
          <el-alert
            v-if="currentRun.config_snapshot.judge?.enabled && currentRun.judge_calibration"
            :title="(currentRun as any).judge_calibration.note"
            :type="(currentRun as any).judge_calibration.calibrated ? 'success' : 'warning'"
            :closable="false"
            show-icon
          />

          <h4 class="section-title">回归规则</h4>
          <div class="summary-grid summary-grid--compact">
            <div class="summary-item" v-for="item in regressionStats" :key="item.label">
              <span class="summary-item__label">{{ item.label }}</span>
              <span class="summary-item__value stat-num">{{ item.value }}</span>
            </div>
          </div>

          </el-collapse-item></el-collapse>
        </template>
        <el-empty
          v-else
          :description="reportError || '请在「评测记录」中选择要查看的报告。'"
          :image-size="80"
        >
          <el-button type="primary" @click="activeTab = 'tasks'">返回评测记录</el-button>
          <el-button v-if="latestCompletedRun" @click="openRun(latestCompletedRun)">打开最近一次已完成报告</el-button>
        </el-empty>
      </el-tab-pane>

      <el-tab-pane label="抽检与回归" name="sampling">
        <EvaluationSampling v-if="activeTab === 'sampling'" :key="projectId || 0" :project="projectId" :datasets="datasets"
          @open="openRun" @history="openSamplingHistory" @refresh-datasets="loadDatasets" />
      </el-tab-pane>
    </el-tabs>

    <EvaluationCreate v-if="creation" :key="creation.key" :target="creation.target" :project="creation.project" :dataset-id="creation.datasetId" :golden="creation.golden" :projects="projects"
      @created="onCreated" @refresh-datasets="loadDatasets" @close="creation = null" @saved="onDatasetSaved" @new-dataset="openNewDataset" />

    <el-drawer v-model="sampleVisible" title="查看证据与人工复核" class="review-drawer" size="min(940px, 100vw)" :before-close="beforeSampleClose">
      <div ref="evidenceTop"></div>
      <section v-if="currentSample && hidingAnswer" class="blind">
        <h3>先核对原文 · 样本 {{ currentSample.id }}</h3>
        <p>根据这段原文，先想想需要检查哪些条件和结果，再对照已生成的需求。</p>
        <div v-for="doc in currentSample.evidence_context.documents" :key="doc.id" class="evidence-source">
          <strong>{{ doc.name }} · 版本 {{ doc.version || '未记录' }}</strong>
          <p class="evidence-text">{{ doc.excerpt || '本次没有可用的原文摘录。' }}</p>
          <small class="muted">只展示评测时保存的摘录，缺少依据时可以选择「暂时无法判断」。</small>
        </div>
        <p v-if="!currentSample.evidence_context.documents.length">本次没有保存原文，请打开需求核对来源。</p>
      </section>
      <div v-if="currentSample && !hidingAnswer" class="toolbar">
        <el-button :disabled="!assetLocation" @click="openSourceAsset">打开当前{{ assetLabel }}</el-button>
        <span class="muted">{{ assetLocation ? '下方为检查时的快照，当前内容可能已变化。' : '没有可打开的原件，以下为检查时的快照。' }}</span>
      </div>
      <template v-if="currentSample && !hidingAnswer">
        <div class="focus-line">
          <strong>{{ sampleDisplayTitle(currentSample,true) }}</strong>
          <span class="meta">{{ targetRefLabel(currentSample.target_ref) }} · 样本 {{ currentSample.id }}</span>
          <p v-if="currentSample.rule_results.duplicate_of">与同批{{ targetRefLabel(currentSample.rule_results.duplicate_of) }}的检查字段一致，请核对业务场景。</p>
          <p v-if="currentSample.issue_codes?.length">{{ issueText(currentSample.issue_codes) }}<span v-if="issueHint">。{{ issueHint }}</span></p>
        </div>
        <section v-if="changedFields.length" class="field-diff">
          <h4>与原报告 {{ comparison?.baseline_run_id }} 的内容对照</h4>
          <div v-for="item in changedFields" :key="item.label" class="field">
            <strong>{{ item.label }}</strong>
            <div><small>修改前</small><p>{{ item.before }}</p></div>
            <div><small>本次复测</small><p>{{ item.after }}</p></div>
          </div>
        </section>
        <div class="evidence-grid"><section><h4 class="section-title">被检查的产出快照</h4>
        <el-descriptions :column="1" border size="small" class="sample-detail">
          <el-descriptions-item v-if="sampleSnapshot.case_id && sampleSnapshot.reasoning_type" label="用例依据">
            {{ reasoningLabel(sampleSnapshot.reasoning_type) }}
            <span v-if="sampleSnapshot.reasoning_type === 'unknown'"> · 请先向业务确认</span>
          </el-descriptions-item>
          <el-descriptions-item v-if="sampleSnapshot.preconditions?.length" label="前置条件">{{ sampleSnapshot.preconditions.join("、") }}</el-descriptions-item>
          <el-descriptions-item label="自动检查">
            <el-tag v-if="invalidReference" type="danger" size="small">基准身份无法核实，原结论不可用</el-tag>
            <el-tag v-else size="small" :type="sampleStatusType(currentSample.overall_status)">{{ sampleStatusLabel(currentSample.overall_status) }}</el-tag>
          </el-descriptions-item>
          <template v-if="sampleTargetType === 'requirement'">
            <el-descriptions-item label="所属模块">{{ sampleSnapshot.module_name || "-" }}</el-descriptions-item>
            <el-descriptions-item label="需求描述">{{ sampleSnapshot.description || "-" }}</el-descriptions-item>
            <el-descriptions-item label="优先级">{{ sampleSnapshot.priority || "-" }}</el-descriptions-item>
            <el-descriptions-item label="依据类型">{{ reasoningLabel(sampleSnapshot.reasoning_type) }}</el-descriptions-item>
            <el-descriptions-item label="审核状态">{{ reviewLabel(sampleSnapshot.review_status) }}</el-descriptions-item>
            <el-descriptions-item label="原文证据">{{ (sampleSnapshot.evidence || []).join("；") || "暂无证据引文" }}</el-descriptions-item>
          </template>
          <template v-else-if="sampleTargetType === 'testpoint'">
            <el-descriptions-item label="业务依据">{{ pointRuleNote(sampleSnapshot.rule_refs) }}</el-descriptions-item>
            <el-descriptions-item label="所属分类">{{ categoryLabel(sampleSnapshot.category) }}</el-descriptions-item>
            <el-descriptions-item label="预期行为">{{ sampleSnapshot.expected_behavior || "-" }}</el-descriptions-item>
            <el-descriptions-item label="优先级">{{ sampleSnapshot.priority || "-" }}</el-descriptions-item>
            <el-descriptions-item label="依据类型">{{ reasoningLabel(sampleSnapshot.reasoning_type) }}</el-descriptions-item>
            <el-descriptions-item label="审核状态">{{ reviewLabel(sampleSnapshot.review_status) }}</el-descriptions-item>
          </template>
          <template v-else-if="sampleTargetType === 'api_testcase'">
            <el-descriptions-item label="请求方法">{{ sampleSnapshot.request?.method || "-" }}</el-descriptions-item>
            <el-descriptions-item label="请求路径">{{ sampleSnapshot.request?.path || "-" }}</el-descriptions-item>
            <el-descriptions-item v-if="requestFields.length" label="请求参数">
              <div v-for="field in requestFields" :key="field.label"><strong>{{ field.label }}</strong>
                <pre class="evidence-text">{{ field.content }}</pre>
              </div>
            </el-descriptions-item>
            <el-descriptions-item label="断言"><pre v-if="sampleSnapshot.assertions?.length" class="evidence-text">{{ JSON.stringify(sampleSnapshot.assertions,null,2) }}</pre><span v-else>未设置</span></el-descriptions-item>
            <el-descriptions-item label="步骤">{{ (sampleSnapshot.steps || []).join(" → ") || "-" }}</el-descriptions-item>
            <el-descriptions-item label="预期结果">{{ sampleSnapshot.expected_result || "-" }}</el-descriptions-item>
          </template>
          <template v-else>
            <el-descriptions-item label="步骤">{{ (sampleSnapshot.steps || []).join(" → ") || "-" }}</el-descriptions-item>
            <el-descriptions-item label="预期结果">{{ sampleSnapshot.expected_result || "-" }}</el-descriptions-item>
          </template>
        </el-descriptions></section>
        <section class="evidence-source"><h4 class="section-title">当时的检查依据</h4>
          <p class="muted">{{ currentSample.evidence_context?.note || '正在读取依据快照' }}</p>
          <template v-if="currentSample.evidence_context?.frozen">
            <div v-for="item in currentSample.evidence_context.requirements" :key="item.id"><strong>{{ item.title }}</strong><p v-if="!currentSample.evidence_context.documents.some(doc => doc.excerpt === item.description)" class="evidence-text">{{ item.description }}</p></div>
            <div v-for="item in currentSample.evidence_context.documents" :key="item.id"><strong>{{ item.name }} · 版本 {{ item.version || '未记录' }}</strong><p class="evidence-text">{{ item.excerpt }}</p><small class="muted">原文摘录，非全文</small></div>
            <div v-for="spec in currentSample.evidence_context.specs || []" :key="spec.id"><strong>接口契约：{{ spec.method }} {{ spec.path }}</strong><el-collapse><el-collapse-item title="查看契约结构"><pre class="evidence-text">{{ JSON.stringify({parameters:spec.params_schema,request:spec.request_body_schema,responses:spec.responses},null,2) }}</pre></el-collapse-item></el-collapse></div>
            <el-collapse v-if="currentSample.evidence_context.rules.length"><el-collapse-item title="相关业务规则"><div v-for="item in currentSample.evidence_context.rules" :key="item.id"><strong>{{ item.name }}</strong><p>{{ item.description }}</p></div></el-collapse-item></el-collapse>
            <div v-if="currentSample.evidence_context.reference"><h4>参考答案快照<span v-if="currentSample.evidence_context.reference.case_id"> · 用例 {{ currentSample.evidence_context.reference.case_id }}</span></h4><p>{{ currentSample.evidence_context.reference.name }}</p><p>{{ (currentSample.evidence_context.reference.steps || []).join(' → ') }}</p><p>{{ currentSample.evidence_context.reference.expected_result || '无文字预期' }}</p>
              <details v-if="currentSample.evidence_context.reference.request" class="snapshot">
                <summary>参考请求与断言</summary>
                <pre>{{ JSON.stringify(currentSample.evidence_context.reference.request,null,2) }}</pre>
                <pre>{{ JSON.stringify(currentSample.evidence_context.reference.assertions,null,2) }}</pre>
              </details>
            </div>
            <p v-if="!currentSample.evidence_context.documents.length && !currentSample.evidence_context.requirements.length && !currentSample.evidence_context.reference" class="muted">没有可展示的原文或参考答案；请核查资产来源关联。</p>
          </template>
        </section></div>

        <details class="snapshot"><summary>{{ invalidReference ? '查看原始记录（结论不可用）' : '查看逐项检查结果' }}（{{ ruleRows.length }}）</summary>
        <el-table :data="ruleRows" class="rule-table" size="small">
          <template v-if="!narrow">
            <el-table-column prop="label" label="指标" width="200" />
            <el-table-column label="结果" width="110">
              <template #default="{ row }">{{ row.statusText }}</template>
            </el-table-column>
            <el-table-column prop="issues" label="问题" min-width="220" />
          </template>
          <el-table-column v-else label="检查项与结果">
            <template #default="{ row }">
              <div class="rule-check"><span>{{ row.label }}</span><el-tag size="small" :type="sampleStatusType(row.status)">{{ row.statusText }}</el-tag></div>
              <p v-if="row.issues !== '-'" class="rule-issues">{{ row.issues }}</p>
            </template>
          </el-table-column>
        </el-table></details>

        <template v-if="judgeInfo.visible">
          <h4 class="section-title">AI 辅助建议 · 仅供人工参考</h4>
          <div v-if="judgeInfo.hint" class="muted" style="line-height: 1.6">{{ judgeInfo.hint }}</div>
          <el-table v-if="judgeFindings.length > 0" :data="judgeFindings" size="small" style="margin-top: 8px">
            <el-table-column label="级别" width="80">
              <template #default="{ row }">{{ judgeSeverityLabel(row.severity) }}</template>
            </el-table-column>
            <el-table-column prop="issue" label="问题" min-width="200" />
            <el-table-column prop="quote" label="原文依据（逐字引用）" min-width="200" />
          </el-table>
        </template>

        <h4 class="section-title">人工复核 · 只记录本次判断，不改原数据</h4>
        <el-alert
          v-if="currentSample.prior_review"
          type="info"
          :closable="false"
          show-icon
          style="margin-bottom: 8px"
          :description="currentSample.prior_review_compatible ? '快照与检查结果一致，可参考此前结论。' : '内容或检查依据已变化（或旧记录信息不足），请重新判断；不会预填旧结论。'"
          :title="`该对象在此前评测任务 ${currentSample.prior_review.run_id} 已复核为「${humanReviewStatusLabel(currentSample.prior_review.status)}」${currentSample.prior_review.note ? '：' + currentSample.prior_review.note : ''}`"
        />
        <el-alert
          v-if="reviewPrefillHint"
          type="info"
          :closable="false"
          show-icon
          style="margin-bottom: 8px"
          :title="reviewPrefillHint"
        />
        <el-radio-group :disabled="reviewSaving" v-model="reviewForm.human_review_status" style="margin-bottom: 8px">
          <el-radio value="confirmed_issue">确认有问题</el-radio><el-radio value="confirmed_clean">确认无问题</el-radio>
          <el-radio value="misreport">误报</el-radio>
          <el-radio value="missed_report">漏报</el-radio>
          <el-radio value="needs_info">暂时无法判断</el-radio>
        </el-radio-group>
        <div class="meta help-review">规则提示有问题但实际符合要求，选「误报」。发现检查遗漏的问题，选「漏报」。</div>
        <el-input :disabled="reviewSaving" v-model="reviewForm.note" type="textarea" :rows="2" placeholder="备注（可选）：原因与来源" style="margin-bottom: 8px" />
        <div style="margin-bottom: 8px">
          <span class="muted">耗时（分钟，可选）</span>
          <el-input-number :disabled="reviewSaving" v-model="reviewForm.duration_minutes" :min="0" size="small" style="width: 100px; margin-left: 8px" />
        </div>


        <template v-if="['confirmed_issue', 'missed_report'].includes(reviewForm.human_review_status)">
          <details class="snapshot"><summary>保存为回归规则（可选）</summary>
          <div class="muted" style="line-height: 1.6; margin-bottom: 8px">
            规则单独保存，确认后可重复检查。
          </div>
          <EvaluationRule @refresh-datasets="loadDatasets" v-if="currentRun?.project_id" :key="currentSample.id" :project="currentRun.project_id"
            :datasets="datasets" :target="sampleTargetType" :dataset-id="currentRun.dataset_id" />
          <p v-else>未归属报告无法添加项目回归规则。</p>
          </details>
        </template>
      </template>
      <template #footer>
        <el-button v-if="hidingAnswer && currentSample" type="primary" :loading="sampleOpeningId === currentSample.id" @click="openSample(currentSample, true)">查看需求与检查结果</el-button>
        <div v-else-if="currentSample" class="review-footer">
          <span v-if="reviewFeedback" class="muted review-feedback" role="status">{{ reviewFeedback }}</span>
          <div class="toolbar">
            <el-button v-if="assetLocation && ['confirmed_issue','missed_report'].includes(reviewForm.human_review_status)"
              :loading="reviewSaving" @click="submitReview(false,true)">保存并打开{{ assetLabel }}</el-button>
            <el-button v-if="hasFollowing" type="primary" :loading="reviewSaving" :disabled="!reviewForm.human_review_status"
              :title="!reviewForm.human_review_status ? '请先选择复核结论' : undefined" @click="submitReview(true)">保存并看下一条</el-button>
            <el-button v-if="reviewRecorded && !hasFollowing" type="primary" :disabled="reviewSaving" @click="returnToReport">返回报告</el-button>
            <el-button v-else :type="hasFollowing ? 'default' : 'primary'" :loading="reviewSaving" :disabled="!reviewForm.human_review_status"
              :title="!reviewForm.human_review_status ? '请先选择复核结论' : undefined" @click="submitReview(false)">保存复核</el-button>
          </div>
        </div>
      </template>
    </el-drawer>
    <el-drawer v-model="datasetVisible" destroy-on-close title="参考基准快照" class="review-drawer" size="min(100vw, max(900px, 55vw))">
      <EvaluationDatasetPreview v-if="currentDataset" :key="currentDataset.id" :dataset="currentDataset"
        :availability="currentAvailability" :type-label="targetTypeLabel(currentDataset.target_type)"
        @compare="startComparison(currentDataset)" />
    </el-drawer>
  </div>
</template>

<script setup lang="ts">
import { ElMessage, ElMessageBox } from "element-plus";
import { computed, nextTick, onUnmounted, ref, watch } from "vue";

import {
  evaluationOverview,
  executeEvaluationRun,
  getEvaluationDataset,
  getEvaluationReport,
  getEvaluationRun,
  getEvaluationSample,
  listEvaluationDatasets,
  listEvaluationRuns,
  listEvaluationSamples,
  reviewEvaluationSample,
  recheckEvaluationRun,
  type EvaluationDataset,
  type EvaluationDatasetListItem,
  type EvaluationDatasetDetail,
  type EvaluationRunReport,
  type EvaluationRunSummary,
  type EvaluationSampleDetail,
  type EvaluationSampleListItem,
} from "@/api/evaluations";
import { type Project } from "@/api/projects";
import EvaluationSampling from "@/components/EvaluationSampling.vue";
import EvaluationRule from "@/components/EvaluationRule.vue";
import EvaluationStart from "@/components/EvaluationStart.vue";
import EvaluationCreate from "@/components/EvaluationCreate.vue";
import ProjectFilter from "@/components/ProjectFilter.vue";
import { useRoute, useRouter, onBeforeRouteLeave, onBeforeRouteUpdate } from "vue-router";
import { formatEvaluationScope, sampleNumberMatch, targetRefLabel } from "@/utils/evaluationSearch";
import EvaluationDatasetPreview from "@/components/EvaluationDatasetPreview.vue";
import { carryEvaluationList, pendingWork, pointRuleNote, createdEvaluationLocation, reviewProgress,
  evaluationSources, evaluationStatuses, readTaskList, recheckReturnId, taskListQuery } from "@/utils/evaluationHistory";
import { projectNameOf, patchQuery, queryEquals } from "@/utils/projectScope";
import { formatDateTime } from "@/utils/datetime";
import {
  categoryLabel,
  humanReviewStatusLabel,
  issueCodeLabel,
  judgeSeverityLabel,
  reasoningLabel,
  reviewLabel,
} from "@/utils/labels";

import { useNarrowLayout } from "@/composables/useNarrowLayout";
import "@/styles/asset-review.css";

const narrow = useNarrowLayout(900);
const route = useRoute();
const router = useRouter();
const activeTab = ref("overview");
const reportOrigin = ref("tasks");
const pageError = ref("");
const reportError = ref("");
const reportLoading = ref(false);
const issueFilter = ref("");
const basisFilter = ref("");
const basisOptions = computed(() => {
  const run = currentRun.value;
  const counts = run?.config_snapshot.basis_counts;
  if (!counts || run?.status !== "completed" || run.scope.evaluated !== run.total_samples) return [];
  return ["unknown","inferred","explicit"].filter(key=>counts[key]>0).map(key=>({key,count:counts[key]}));
});
function selectBasis(key:string) {
  basisFilter.value = basisFilter.value === key ? "" : key;
}
const reviewFilter = ref("");
const reviewSaving = ref(false);
let scopeReady = false;
const initialLoading = ref(true);
const scopeUnavailable = ref(false);
let datasetDetailSeq = 0;
let scopeSeq = 0;
let reportSeq = 0;
let sampleSeq = 0;
let detailSeq = 0;
const rechecking = ref(false);
const sampleOpeningId = ref<number | null>(null);
const currentRun = ref<EvaluationRunReport | null>(null);
const comparison = computed(() => currentRun.value?.comparison);
const showUnchanged = ref(false);
const changePanels = ref<string[]>([]);
// 少量修改进入报告即可核对。刷新同一份报告时保留用户手动的展开状态。
watch(() => comparison.value?.comparable ? currentRun.value?.id : null, () => {
  const changed = comparison.value?.items.filter(item => item.content_changed || item.change !== "unchanged").length || 0;
  changePanels.value = changed > 0 && changed <= 5 ? ["changes"] : [];
  showUnchanged.value = false;
});
const editedSampleCount = computed(() => comparison.value?.items.filter(item => item.content_changed).length || 0);
const fullyUnchanged = computed(() => comparison.value?.items.filter(item => !item.content_changed && item.change === "unchanged").length || 0);
const comparisonRows = computed(() => (comparison.value?.items || [])
  .filter(item => showUnchanged.value || item.content_changed || item.change !== "unchanged")
  .sort((a,b) => Number(!a.new_issues.length) - Number(!b.new_issues.length)));
async function openComparison(id:number) {
  if (!currentRun.value) return;
  const run = currentRun.value.id;
  const sample = await getEvaluationSample(run,id);
  if (currentRun.value?.id === run) await openSample(sample);
}
const savedReview = ref("");
let restoringRoute = false;
const reviewSummary = computed(() => currentRun.value?.review_summary || {
  pending:0, reviewed:0, confirmed_issues:0, confirmed_clean:0, needs_info:0, unreviewed_unknown:0, ai_signals:0,
});
const unknownToReview = computed(() => basisOptions.value.some(item => item.key === "unknown") ? reviewSummary.value.unreviewed_unknown : 0);
const hasFollowing = computed(() => {
  const index = samples.value.findIndex(row => row.id === currentSample.value?.id);
  return index >= 0 && (index + 1 < samples.value.length || samplePage.value * sampleSize.value < sampleTotal.value);
});
const reviewChoices = computed(() => [
  {value:"",label:"全部样本"},
  {value:"pending",label:"待处理 " + reviewSummary.value.pending},
  {value:"unreviewed",label:"未复核"},
  {value:"reviewed",label:"已复核"},
  ...((reviewSummary.value.needs_info && reviewSummary.value.pending > reviewSummary.value.needs_info) || reviewFilter.value === "needs_info"
    ? [{value:"needs_info",label:"待补信息 " + reviewSummary.value.needs_info}] : []),
]);
const reviewDirty = computed(() => sampleVisible.value && JSON.stringify(reviewForm.value) !== savedReview.value);
const reviewRecorded = computed(() => !reviewDirty.value && !!currentSample.value?.human_review_status &&
  currentSample.value.human_review_status === reviewForm.value.human_review_status);
const reviewFeedback = computed(() => reviewSaving.value ? "正在保存…" :
  reviewProgress(reviewForm.value.human_review_status, reviewRecorded.value,
    reviewSummary.value.pending, unknownToReview.value, hasFollowing.value));

function returnToReport() {
  if (!reviewRecorded.value || reviewSaving.value) return;
  sampleVisible.value = false;
  syncLocation();
}


const VALID_REVIEW_STATUSES = ["confirmed_clean","confirmed_issue","misreport","missed_report","needs_info"];
function openSamplingHistory() {
  pendingOnly.value = false;
  runSearch.value = "";
  runStatus.value = "";
  runSource.value = "sampling";
  runsPage.value = 1;
  activeTab.value = "tasks";
}
const projects = ref<Project[]>([]);
const projectId = ref<number | null>(null);
const runs = ref<EvaluationRunSummary[]>([]);
const loading = ref(false);
const executingId = ref<number | null>(null);
const runsPage = ref(1);
const runsSize = ref(20);
const runsListTotal = ref(0);
const samples = ref<EvaluationSampleListItem[]>([]);
const samplesLoading = ref(false);
const sampleError = ref("");
let sampleRequestKey = "";
let sampleRequest: Promise<boolean> | undefined;
const sampleFilter = ref("");
const sampleSearch = ref("");
const sampleQuery = ref("");
let queryDelay: number | undefined;
watch(sampleSearch, value => {
  window.clearTimeout(queryDelay);
  if (value.trim() === sampleQuery.value) return;
  queryDelay = window.setTimeout(() => { sampleQuery.value = value.trim(); }, value ? 220 : 0);
});
const samplePage = ref(1);
const sampleSize = ref(20);
const sampleTotal = ref(0);
const sampleVisible = ref(false);
const evidenceTop = ref<HTMLElement>();
const currentSample = ref<EvaluationSampleDetail | null>(null);
const reviewForm = ref<{ human_review_status: string; note: string; duration_minutes: number | null }>({
  human_review_status: "",
  note: "",
  duration_minutes: null,
});
// docs/plans/53 修复 4：预填来源提示（当前结论优先；其次历史结论预填）
const reviewPrefillHint = ref("");
const issueDistribution = ref<Record<string, number>>({});

function targetTypeLabel(type: string | null | undefined): string {
  if (type === "mixed") return "需求与测试点";
  if (type === "api_testcase") return "接口用例";
  if (type === "requirement") return "需求分析";
  if (type === "testpoint") return "需求测试点";
  return "功能用例";
}

const overviewRuns = ref<EvaluationRunSummary[]>([]);
const overviewLoading = ref(false);
const overviewRunsTotal = ref(0);
const overviewTotalSamples = ref(0);
const pendingOverview = ref<Record<string,number>>({});
const pendingHistory = ref<Record<string,number>>({});
const basisOverview = ref<Record<string,number>>({});
const basisHistory = ref<Record<string,number>>({});
const basisFor = (row:EvaluationRunSummary) => (activeTab.value === "overview" ? basisOverview : basisHistory).value[row.id];
const visibleRuns = computed(() => activeTab.value === "overview" ? overviewRuns.value : runs.value);
const work = ref<ReturnType<typeof pendingWork>>();
const resumeRun = computed(() => work.value ? work.value.run :
  overviewRuns.value.find(r => r.status === "completed" && pendingOverview.value[r.id]));
const pendingFor = (row:EvaluationRunSummary) => (activeTab.value === "overview" ? pendingOverview : pendingHistory).value[row.id];
const runSearch = ref("");
const runStatus = ref("");
const runSource = ref("");
const pendingOnly = ref(false);
const runFilters = computed(() => !!(runSearch.value || runStatus.value || runSource.value || pendingOnly.value));
function resetRunFilters() { runSearch.value = ""; runStatus.value = ""; runSource.value = ""; pendingOnly.value = false; }
function showHistory(todo: boolean) {
  resetRunFilters();
  pendingOnly.value = todo;
  if (todo) runStatus.value = "completed";
  runsPage.value = 1;
  activeTab.value = "tasks";
}
let runTimer: number | undefined;
let runsSeq = 0;
let overviewSeq = 0;
watch([runSearch,runStatus,runSource,pendingOnly], ([q],[previous]) => {
  if (!scopeReady || restoringRoute) return;
  runsSeq++;
  window.clearTimeout(runTimer);
  runsPage.value = 1;
  if (activeTab.value === "tasks") {
    syncLocation();
    loading.value = true;
    runTimer = window.setTimeout(loadRuns, q === previous ? 0 : 240);
  }
});

watch([runsPage, runsSize], () => {
  if (!scopeReady || restoringRoute || activeTab.value !== "tasks") return;
  syncLocation();
  void loadRuns();
});

async function openBasisReview(row:EvaluationRunSummary) {
  await openRun(row);
  if (currentRun.value?.id === row.id && activeTab.value === "report") await startReview("unknown");
}

async function openPending(row:EvaluationRunSummary) {
  await openRun(row,false,"pending");
  if (currentRun.value?.id === row.id && activeTab.value === "report") await startReview();
}
async function executeAndOpen(row:EvaluationRunSummary) {
  const scope = scopeSeq;
  await execute(row);
  if (scope === scopeSeq) await openRun(row);
}
async function startReview(basis = "") {
  clearSampleFilters();
  reviewFilter.value = basis ? "unreviewed" : "pending";
  basisFilter.value = basis;
  await reviewMatches();
}
async function reviewMatches() {
  const run = currentRun.value?.id;
  samplePage.value = 1;
  await nextTick();
  if (await requestSamples() && samples.value[0] && run === currentRun.value?.id && activeTab.value === "report") {
    await openSample(samples.value[0]);
  }
}

const METRIC_LABELS: Record<string, string> = {
  structure_completeness: "结构完整率",
  association: "需求/测试点关联率",
  expected_verifiability: "预期结果可验证性",
  traceability: "需求追溯率",
  duplicate_detection: "重复用例率",
  contract_conformance: "接口契约一致率",
  request_completeness: "请求完整率",
  // docs/plans/55：接口来源分层评测——契约/文档/业务需求三维度（旧 run 的 traceability 兼容展示）
  contract_source: "契约来源追溯",
  document_source: "文档来源追溯",
  business_association: "业务需求关联",
  reference_match: "金标对照一致率",
  structure: "结构完整率",
  evidence_traceable: "证据可追溯率",
  state_consistency: "状态一致率",
  expected_verifiable: "预期可判定率",
  duplicate: "重复候选率",
};

function statusLabel(status: string | null | undefined): string {
  const map: Record<string, string> = { pending: "待执行", running: "执行中", completed: "已完成", failed: "失败" };
  const key = status || "";
  return map[key] || key;
}
function statusTagType(status: string | null | undefined): string {
  const map: Record<string, string> = { pending: "info", running: "warning", completed: "info", failed: "danger" };
  return map[status || ""] || "info";
}
function sourceScope(row: EvaluationRunSummary) {
  const label = sourceLabel(row.source_type || "");
  const id = /^(?:requirement|doc|dataset|generation_batch|run):([1-9][0-9]*)$/.exec(row.source_ref || "")?.[1];
  if (!id) return label;
  if (row.source_type === "recheck") return "复测报告 " + id;
  if (row.source_type === "dataset") return "基准 " + id;
  return label + " " + id;
}

function sourceLabel(source: string): string {
  const map: Record<string, string> = {
    generation_batch: "生成批次",
    requirement: "按需求",
    document: "按文档",
    manual_selection: "项目内选取",
    dataset: "金标数据集",
    auto: "生成后自动检查",
    recheck: "当前版本复测",
    sampling: "抽样复核",
  };
  return map[source] || source;
}
function sampleStatusLabel(status: string | null | undefined): string {
  const map: Record<string, string> = { passed: "通过", needs_review: "待复核", failed: "失败", skipped: "跳过", not_applicable: "不适用" };
  const key = status || "";
  return map[key] || key;
}
function sampleStatusType(status: string | null | undefined): string {
  const map: Record<string, string> = { passed: "success", needs_review: "warning", failed: "danger", skipped: "info", not_applicable: "info" };
  return map[status || ""] || "info";
}

/** 后端自动生成的名称含 ISO 时间（2026-12-07T06:18:35），展示层统一换成可读格式。 */
function formatGeneratedName(value: string | null | undefined, sourceRef?: string | null): string {
  const text = formatEvaluationScope(String(value ?? "").trim(), sourceRef);
  if (!text) return "-";
  // 仅转换平台生成的 UTC 时间后缀，避免改写用户名称里的业务时间。
  return text.replace(/^((?:自动(?:需求|测试点)检查|(?:功能用例|接口用例|需求|测试点)质量评测|金标集)-)(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?Z?)$/,
    (original, prefix, stamp) => {
      const local = formatDateTime(stamp);
      return local === "-" ? original : prefix + local;
    });
}

function isBlind(row?: { target_snapshot?: Record<string, any>; human_review_status?: string | null } | null) {
  return !!row?.target_snapshot?.blind && !row.human_review_status;
}
const revealed = ref(false);
const hidingAnswer = computed(() => isBlind(currentSample.value) && !revealed.value);

function sampleDisplayTitle(row: EvaluationSampleListItem | null | undefined, show = false): string {
  if (!row) return "-";
  if (!show && isBlind(row)) return "原文抽检 · 揭晓前隐藏需求";
  const snapshot = row.target_snapshot || {};
  const title = snapshot.name || snapshot.title;
  return title ? String(title) : targetRefLabel(row.target_ref);
}

function reviewNote(row: EvaluationSampleListItem) {
  const note = row.human_review_note?.trim();
  if (!note || !row.human_review_status || isBlind(row)) return "";
  return (row.human_review_status === "needs_info" ? "待确认 · " : "备注 · ") + note;
}
function issueText(codes: string[] | null | undefined): string {
  const labels = (codes || []).map(issueCodeLabel);
  return labels.length ? labels.join("、") : "-";
}

const suggestions: Record<string,string> = {
  vague_expected_result:"请核对操作后应显示的状态、数值或提示。",
  source_rule_conflict:"原文对同一条件有不同要求。请先澄清适用规则，再复核用例的预期。",
  vague_expected:"写清操作后的状态、数值或提示，便于判断是否满足要求。",
  empty_expected:"补充执行这些步骤后应观察到的具体结果。",
  empty_steps:"请补充从前置条件到验证结果的操作步骤。",
  spec_missing:"请核对接口对应的 OpenAPI 定义，确认方法和路径是否仍有效。",
  spec_invalid:"请核对原接口定义和当前关联关系。",
  no_evidence:"请查看当时的原文，确认哪一句支持这条需求。",
  quote_not_in_source:"请对照文档版本核查原句，无法确认时标为暂时无法判断。",
  invalid_association:"请检查关联的需求或测试点是否已失效。",
  not_traceable:"请核对来源需求及其关联的测试点。",
  case_point_requirement_mismatch:"请核对用例和测试点各自所属的需求。更正关联后重新选样评测。",
};
const issueHint = computed(() => currentSample.value?.issue_codes.map(code => suggestions[code]).find(Boolean));
const sampleSnapshot = computed<Record<string, any>>(() => currentSample.value?.target_snapshot || {});
const diffLabels: Record<string,string> = {
  name:"用例名称", title:"标题", preconditions:"前置条件", steps:"步骤", expected_result:"预期结果",
  description:"需求描述", expected_behavior:"预期行为",
};
function fieldText(value: unknown) {
  return (Array.isArray(value) ? value.join(" → ") : String(value ?? "")) || "未填写";
}
const requestLabels: Record<string, string> = {
  method:"请求方法", path:"请求路径", path_template:"路径模板", path_params:"路径参数",
  query:"查询参数", headers:"请求头", body:"请求体", mutation:"参数变更",
};
const requestFields = computed(() => Object.entries(sampleSnapshot.value.request || {})
  .filter(([key, value]) => !["method", "path", "path_template"].includes(key) && value != null &&
    (typeof value !== "object" || Object.keys(value).length > 0))
  .map(([key, value]) => ({label:requestLabels[key] || key, content:JSON.stringify(value, null, 2)})));
function apiChangeLabel(path: string) {
  const assertion = path.match(/^assertions\[(\d+)\](?:\.(.+))?$/);
  if (assertion) {
    const part = assertion[2] || "";
    const names: Record<string,string> = {expect:"期望值", path:"取值路径", type:"类型"};
    return "接口断言 " + (Number(assertion[1]) + 1) + (part ? " · " + (names[part] || part) : "");
  }
  if (path === "assertions") return "接口断言";
  const [, key, ...rest] = path.split(".");
  return (requestLabels[key] || key || "接口请求") + (rest.length ? " · " + rest.join(".") : "");
}
const changedFields = computed(() => {
  const changes = currentSample.value?.previous_fields || {};
  const fields = Object.entries(changes).filter(([key]) => diffLabels[key])
    .map(([key, previous]) => ({label:diffLabels[key], before:fieldText(previous), after:fieldText(sampleSnapshot.value[key])}));
  for (const item of changes.api_changes || []) {
    fields.push({label:apiChangeLabel(item.path) + (item.protected ? "（敏感值已变更）" : ""), before:item.before, after:item.after});
  }
  return fields;
});
const sampleTargetType = computed(() => currentSample.value?.target_snapshot?.chain || currentRun.value?.target_type || "");
const sampleSearchHint = computed(() => {
  const type = currentRun.value?.target_type || "";
  const label = type === "mixed" || type === "requirement" ? "需求" : type === "testpoint" ? "测试点" : "用例";
  return type === "mixed" ? "搜索标题、原件编号或样本号" : "搜索标题、" + label + "编号或样本号";
});
const sampleTitleLabel = computed(() => {
  if (currentRun.value?.target_type === "mixed" && !sampleVisible.value) return "样本标题";
  if (sampleTargetType.value === "requirement") return "需求标题";
  if (sampleTargetType.value === "testpoint") return "测试点标题";
  return "用例标题";
});

// docs/plans/52 D3/D4：报告真相——评测范围（匹配/实评/截断）、样本构成、唯一质量结论、降级提示
const reportScope = computed(() => {
  const scope = (currentRun.value as any)?.scope;
  if (!scope) return { matched: currentRun.value?.total_samples ?? 0, evaluated: currentRun.value?.total_samples ?? 0, truncated: false, limit: 200 };
  return scope;
});
// docs/plans/55：报告顶部资产状态构成（approved/draft/needs_review…）
const assetStatusText = computed(() => {
  const status = (currentRun.value as any)?.asset_status || {};
  const parts: string[] = [];
  if (status.approved) parts.push(`已通过 ${status.approved}`);
  if (status.draft) parts.push(`草稿 ${status.draft}`);
  if (status.needs_review) parts.push(`待复核 ${status.needs_review}`);
  if (status.rejected) parts.push(`已驳回 ${status.rejected}`);
  if (status.other) parts.push(`其他 ${status.other}`);
  return parts.length ? parts.join(" / ") : "-";
});
const invalidReference = computed(() => currentRun.value?.quality_conclusion?.code === "reference_mismatch");
const qualityConclusion = computed(() => {
  const conclusion=currentRun.value?.quality_conclusion;
  if (!conclusion) return null;
  if (conclusion.code === "no_issues" && (reviewSummary.value.confirmed_issues || reviewSummary.value.needs_info)) {
    const {confirmed_issues, needs_info} = reviewSummary.value;
    const details = [
      confirmed_issues && ("人工已确认 " + confirmed_issues + " 条有问题"),
      needs_info && (needs_info + " 条待补信息，可在待处理中查看复核备注"),
      unknownToReview.value && (unknownToReview.value + " 条依据尚未核实"),
    ].filter(Boolean).join("，");
    return { ...conclusion, severity: confirmed_issues ? "warning" : "info",
      label: confirmed_issues ? "规则未报错，人工复核发现问题" : "规则未报错，仍需补充信息",
      text: details + "。" };
  }
  if (conclusion.code === "no_issues" && unknownToReview.value) {
    return { ...conclusion, severity:"info", label:"规则未发现问题，仍有依据需要核实",
      text:"其中 " + unknownToReview.value + " 条用例缺少明确的需求依据，尚未人工复核。请对照原文确认预期。" };
  }
  return {...conclusion,text:String(conclusion.text).replace(/\b[a-z]+(?:_[a-z]+)+\b/g, code=>issueCodeLabel(code))};
});
const degradedMessage = computed(() => currentRun.value?.degraded
  ? currentRun.value.degraded_message.replace("LLM 评审", "AI 辅助评审") : "");

const judgeInfo = computed(() => {
  const judge = currentSample.value?.judge_results || {};
  const status = String(judge.status || "");
  if (!status) return { visible: false, hint: "" };
  if (status === "ok") {
    if (judge.calibrated === false) {
      return { visible: true, hint: "评审器未校准：以下 LLM 建议仅作筛查线索，不进入质量结论。" };
    }
    return { visible: true, hint: judgeFindings.value.length ? "" : "LLM 复核未发现问题线索。" };
  }
  if (status === "invalid_evidence") return { visible: true, hint: "AI 返回的依据未能在原文中验证，不能据此判断无问题，请人工核实。" };
  if (status === "unavailable") {
    return { visible: true, hint: judge.note || "AI 辅助不可用，请检查模型配置。本次仅展示规则检查结果。" };
  }
  if (status === "uncalibrated") {
    return { visible: true, hint: judge.note || "评审器未校准，LLM 建议仅作筛查、不进入汇总。" };
  }
  return { visible: true, hint: judge.note || "LLM 复核结果不可用。" };
});

const regressionStats = computed(() => {
  const summary = (currentRun.value as any)?.regression_summary || {};
  return [
    { label: "总数", value: summary.total ?? 0 },
    { label: "已确认", value: summary.confirmed ?? 0 },
    { label: "待确认", value: summary.draft ?? 0 },
    { label: "已忽略", value: summary.dismissed ?? 0 },
  ];
});

/** 评测报告空态的快捷入口：当前项目最近一条已完成任务（列表按创建倒序）。 */
const latestCompletedRun = computed(() => runs.value.find((item) => item.status === "completed") || null);

const metricRows = computed(() => {
  const summary = currentRun.value?.metric_summary || {};
  const rows: any[] = [];
  for (const [code, label] of Object.entries(METRIC_LABELS)) {
    const item = summary[code];
    if (!item) continue;
    if (code === "duplicate_detection" || code === "duplicate") {
      rows.push({label,numerator:item.count ?? item.numerator,denominator:item.denominator,
        text:`重复候选 ${item.count ?? item.numerator} 条 · 占 ${item.value ?? "—"}%`});
    } else if (code === "expected_verifiability") {
      rows.push({
        label,
        numerator: item.passed_count ?? "-",
        denominator: item.denominator ?? "-",
        text: `通过 ${item.passed_count} · 待确认 ${item.vague_count + (item.conflict_count || 0)} · 失败 ${item.failed_count}（${item.value == null ? "无可评测样本" : "通过率 " + item.value + "%"}）`,
      });
    } else {
      // docs/plans/56：不适用/跳过原因来自报告 not_applicable_reasons/skipped_reasons（不再是缺陷问题码）
      const report = currentRun.value as any;
      const naReasons = report?.not_applicable_reasons?.[code] || {};
      const skReasons = report?.skipped_reasons?.[code] || {};
      const naText = Object.entries(naReasons)
        .map(([reason, count]) => `${issueCodeLabel(reason)}×${count}`)
        .join("、");
      const skText = Object.entries(skReasons)
        .map(([reason, count]) => `${issueCodeLabel(reason)}×${count}`)
        .join("、");
      const extra =
        (item.not_applicable ?? 0) > 0
          ? ` · 不适用 ${item.not_applicable}${naText ? `（${naText}，不判失败）` : "（不判失败）"}`
          : (item.skipped ?? 0) > 0
            ? ` · 跳过 ${item.skipped}${skText ? `（${skText}）` : ""}`
            : "";
      rows.push({
        label,
        numerator: item.numerator ?? "-",
        denominator: item.denominator ?? "-",
        text: item.value == null ? `无可评测样本${extra}` : `${item.value}%${extra}`,
      });
    }
  }
  return rows;
});

const issueRows = computed(() =>
  Object.entries(issueDistribution.value)
    .map(([code, count]) => ({ code, label: issueCodeLabel(code), count }))
    .sort((a, b) => b.count - a.count),
);

const ruleRows = computed(() => {
  const results = currentSample.value?.rule_results || {};
  const rows: any[] = [];
  for (const [code, label] of Object.entries(METRIC_LABELS)) {
    const item = results[code];
    if (!item || typeof item === "boolean") continue;
    rows.push({
      label,
      status: item.status,
      statusText: sampleStatusLabel(item.status),
      issues: (item.issues || []).map((issue: string) => issueCodeLabel(issue)).join("、") || "-",
    });
  }
  if (typeof results.duplicate_candidate === "boolean") {
    const hit = results.duplicate_candidate;
    rows.push({
      label:"重复检测", status:hit ? "needs_review" : "passed", statusText:hit ? "重复候选" : "未发现重复",
      issues:hit ? (results.duplicate_of ? "与"+targetRefLabel(results.duplicate_of)+"的检查字段相同" : "同批存在重复候选") : "仅在本批样本中比较",
    });
  }
  return rows;
});

function onProjectsReady(items: Project[]) {
  scopeUnavailable.value = false;
  projects.value = items;
  void nextTick().then(async () => {
    scopeReady = true;
    try { await restoreRoute(true); }
    finally { initialLoading.value = false; }
  });
}

async function refreshScope() {
  if (!scopeReady) return;
  pageError.value = "";
  await Promise.all([loadRuns(), loadOverview(), loadDatasets()]);
}

async function loadOverview() {
  const project = projectId.value; const seq = scopeSeq;
  const ticket = ++overviewSeq;
  overviewLoading.value = true;
  try {
    const [page, overview] = await Promise.all([
      listEvaluationRuns({project_id:project || undefined,page:1,size:5,include_pending:true}), evaluationOverview(project || undefined, true),
    ]);
    if (seq !== scopeSeq || project !== projectId.value) return;
    if (ticket !== overviewSeq) return;
    work.value = pendingWork(overview, project || 0);
    pendingOverview.value = page.pending_counts || {};
    basisOverview.value = page.basis_review_counts || {};
    overviewRuns.value = page.items; overviewRunsTotal.value = overview.total_runs;
    overviewTotalSamples.value = overview.total_samples;

  } catch {
    if (seq === scopeSeq && ticket === overviewSeq) {
      work.value = undefined;
      overviewRuns.value = [];
      pageError.value = "评测记录加载失败，无法判断当前是否有数据。请重试。";
    }
  }
  finally { if (seq === scopeSeq && ticket === overviewSeq) overviewLoading.value = false; }
}

async function loadRuns() {
  const project = projectId.value; const seq = scopeSeq;
  const ticket = ++runsSeq;
  window.clearTimeout(runTimer);
  loading.value = true;
  try {
    const page = await listEvaluationRuns({project_id:project || undefined,page:runsPage.value,size:runsSize.value,
      include_pending:true,pending_only:pendingOnly.value || undefined,q:runSearch.value.trim() || undefined,status:runStatus.value || undefined,source_type:runSource.value || undefined});
    if (ticket !== runsSeq) return;
    pendingHistory.value = page.pending_counts || {};
    basisHistory.value = page.basis_review_counts || {};
    if (seq !== scopeSeq || project !== projectId.value) return;
    const lastPage = Math.max(1, Math.ceil(page.total / runsSize.value));
    if (runsPage.value > lastPage) {
      runsPage.value = lastPage;
      if (restoringRoute || activeTab.value !== "tasks") await loadRuns();
      return;
    }
    runs.value = page.items; runsListTotal.value = page.total;
    const running = page.items.find(item => item.status === "running");
    if (running) void startPolling(running.id);
  } catch { if (seq === scopeSeq && ticket === runsSeq) {
    runs.value = [];
    runsListTotal.value = 0;
    pageError.value = "评测记录加载失败，请重试。";
  } }
  finally { if (seq === scopeSeq && ticket === runsSeq) loading.value = false; }
}

let pollTimer: number | null = null;
let pollInFlight = false;
let pollFailures = 0;

function stopPolling() {
  if (pollTimer !== null) {
    clearInterval(pollTimer);
    pollTimer = null;
  }
}

async function startPolling(runId: number) {
  stopPolling();
  const scope = scopeSeq;
  pollFailures = 0;
  pollTimer = window.setInterval(async () => {
    if (pollInFlight) return;
    pollInFlight = true;
    try {
      const run = await getEvaluationRun(runId);
      if (scope !== scopeSeq) return;
      pollFailures = 0;
      const index = runs.value.findIndex((item) => item.id === runId);
      if (index >= 0) {
        runs.value[index] = { ...runs.value[index], ...run };
      }
      if (currentRun.value?.id === runId) await Promise.all([refreshReport(),loadSamples()]);
      if (run.status !== "running") {
        stopPolling();
        if (run.status === "completed") {
          ElMessage.success(`评测完成：${run.total_samples} 条样本，失败 ${run.failed_samples} 条`);
        } else if (run.status === "failed") {
          ElMessage.error(`评测失败：${run.error_message || "未知错误"}`);
        }
        await Promise.all([loadRuns(), loadOverview()]);
      }
    } catch {
      if (scope !== scopeSeq) return;
      pollFailures += 1;
      if (pollFailures >= 3) {
        stopPolling();
        ElMessage.warning("评测进度拉取连续失败，请手动刷新");
      }
    } finally {
      pollInFlight = false;
    }
  }, 2000);
}

async function loadDatasets() {
  const project = projectId.value; const seq = scopeSeq;
  datasetsLoading.value=true;
  try {
    const page=await listEvaluationDatasets({project_id:project || undefined});
    if (seq === scopeSeq && project === projectId.value) datasets.value=page.items;
  } catch { if (seq === scopeSeq) pageError.value="参考基准加载失败，请重试。"; }
  finally { if (seq === scopeSeq) datasetsLoading.value=false; }
}

let creationKey = 0;
const creation = ref<{key:number;project:number | null;target?:string;datasetId?:number;golden?:boolean} | null>(null);
function openCreate() { openForTarget(); }
function openForTarget(target?:string) {
  creation.value = {key:++creationKey,project:projectId.value,target};
}
function openCreateDataset() {
  creation.value = {key:++creationKey,project:projectId.value,golden:true};
}
function openNewDataset(project:number | null,target:string) {
  creation.value = {key:++creationKey,project,target,golden:true};
}
function startComparison(row: EvaluationDataset) {
  if (!row.project_id || !row.target_type || datasets.value.find(d => d.id === row.id)?.matched_count === 0) return;
  datasetVisible.value=false;
  creation.value = {key:++creationKey,project:row.project_id,target:row.target_type,datasetId:row.id};
}
async function onDatasetSaved(row: EvaluationDataset) {
  creation.value = null;
  if (row.project_id && row.project_id !== projectId.value) {
    await router.push({query:createdEvaluationLocation(row.project_id)});
    return;
  }
  activeTab.value = "datasets";
  await nextTick();
  syncLocation();
  await loadDatasets();
}
async function onCreated(run: EvaluationRunSummary, executeAfter: boolean) {
  creation.value = null;
  const changedProject = !!run.project_id && run.project_id !== projectId.value;
  if (changedProject && run.project_id) {
    await router.push({query:createdEvaluationLocation(run.project_id, run.id, activeTab.value === "sampling")});
    await nextTick();
  }
  if (executeAfter) await execute(run);
  else ElMessage.success("已保存待执行任务，可在报告中启动。");
  if (changedProject || run.project_id !== projectId.value) return;
  await openRun(run);
  void Promise.all([loadRuns(), loadOverview()]);
}

async function execute(row: EvaluationRunSummary) {
  if (executingId.value !== null) {
    if (executingId.value !== row.id) {
      ElMessage.info("已有评测任务正在执行，请等待其完成后再执行其他任务");
    }
    return;
  }
  executingId.value = row.id;
  try {
    await executeEvaluationRun(row.id);
    ElMessage.success("评测已开始（后台执行）");
    await startPolling(row.id);
  } catch {
    /* 拦截器已提示 */
  } finally {
    executingId.value = null;
  }
}

async function openRun(row: EvaluationRunSummary, preserve = false, filter = "") {
  if (!preserve && !(await allowDiscardReview())) return;
  const seq=++reportSeq;
  reportLoading.value=true;
  try {
    const report=await getEvaluationReport(row.id);
    if (seq !== reportSeq) return;
    if (!reportMatchesScope(report, row.id)) throw new Error("评测报告与所选任务或项目不一致");
    clearSampleContext();
    reportError.value = "";
    currentRun.value=report; issueDistribution.value=report.issue_distribution || {};
    if (!preserve) { basisFilter.value=""; sampleSearch.value=sampleQuery.value=""; showUnchanged.value=false; samplePage.value=1; sampleFilter.value=""; issueFilter.value=""; reviewFilter.value=filter; sampleVisible.value=false; }
    if (activeTab.value !== "report") reportOrigin.value = activeTab.value === "sampling" ? "sampling" : "tasks";
    activeTab.value="report";
    await loadSamples();
    if (seq !== reportSeq || activeTab.value !== "report") return;
    syncLocation();
    if (report.status === "running") void startPolling(report.id);
  } catch {
    if (seq === reportSeq) {
      clearSampleContext();
      currentRun.value = null;
      reportError.value = "报告未能加载或与当前范围不符，请返回评测记录重试。";
      if (activeTab.value !== "report") ElMessage.error("未能打开该报告，请刷新记录后重试。");
    }
  }
  finally { if (seq === reportSeq) reportLoading.value=false; }
}
function reportMatchesScope(report: EvaluationRunReport, id: number) {
  const scope = projectId.value;
  return report.id === id && (!scope || report.project_id === (scope === -1 ? null : scope));
}

async function reloadReport() {
  reportLoading.value=true;
  try { await Promise.all([refreshReport(), loadSamples()]); }
  finally {reportLoading.value=false;}
}
async function refreshReport() {
  if (!currentRun.value) return;
  const id = currentRun.value.id;
  const seq = reportSeq;
  try {
    const report = await getEvaluationReport(id);
    if (seq !== reportSeq || currentRun.value?.id !== id) return;
    if (!reportMatchesScope(report, id)) throw new Error("评测任务不一致");
    reportError.value = "";
    currentRun.value = report;
    issueDistribution.value = report.issue_distribution || {};
  } catch {
    if (seq === reportSeq && currentRun.value?.id === id) reportError.value = "报告更新失败，仍显示上次读取的内容，请重试。";
  }
}

function clearSampleContext() {
  ++sampleSeq;
  ++detailSeq;
  sampleRequest = undefined;
  sampleRequestKey = "";
  sampleOpeningId.value = null;
  currentSample.value = null;
  sampleVisible.value = false;
  samples.value = [];
  sampleTotal.value = 0;
  samplesLoading.value = false;
  sampleError.value = "";
}

// 只对同一次路由同步复用当前页，主动刷新、保存后刷新及轮询均重新请求。
function loadSamples() {
  return requestSamples(true);
}

function requestSamples(force = false): Promise<boolean> {
  if (!currentRun.value) return Promise.resolve(false);
  const run = currentRun.value.id;
  const params = {
    q: sampleQuery.value || undefined,
    basis: basisFilter.value || undefined,
    overall_status: sampleFilter.value || undefined,
    issue: issueFilter.value || undefined,
    review_filter: reviewFilter.value || undefined,
    page: samplePage.value,
    size: sampleSize.value,
  };
  const key = JSON.stringify([run, params]);
  if (sampleRequestKey === key && sampleRequest && !force) return sampleRequest;
  const seq = ++sampleSeq;
  if (sampleRequestKey !== key) {
    samples.value = [];
    sampleTotal.value = 0;
  }
  sampleRequestKey = key;
  samplesLoading.value = true;
  sampleError.value = "";
  sampleRequest = (async () => {
    try {
      const page = await listEvaluationSamples(run, params);
      if (seq !== sampleSeq || currentRun.value?.id !== run) return false;
      if (page.page !== params.page || page.size !== params.size ||
          page.items.some(item => item.run_id !== run) || !Number.isInteger(page.total) || page.total < page.items.length) {
        throw new Error("样本与报告范围不符");
      }
      samples.value = page.items;
      sampleTotal.value = page.total;
      return true;
    } catch {
      if (seq === sampleSeq && currentRun.value?.id === run) {
        samples.value = [];
        sampleTotal.value = 0;
        sampleError.value = "无法核对本次报告的样本，请重新加载。";
      }
      return false;
    } finally {
      if (seq === sampleSeq) samplesLoading.value = false;
    }
  })();
  return sampleRequest;
}

async function openSample(row: EvaluationSampleListItem | EvaluationSampleDetail, reveal = false) {
  if (!(await allowDiscardReview()) || !currentRun.value) return;
  const seq=++detailSeq; const run=currentRun.value.id;
  sampleOpeningId.value=row.id;
  let detail: EvaluationSampleDetail;
  try {
    detail = !reveal && !isBlind(row) && "evidence_context" in row ? row : await getEvaluationSample(run, row.id, reveal);
  } catch {
    if (seq === detailSeq && currentRun.value?.id === run) {
      ElMessage.error("无法打开样本详情，保留当前内容，请重新点击详情。");
    }
    return;
  } finally {if(seq===detailSeq) sampleOpeningId.value=null;}
  if (seq!==detailSeq || currentRun.value?.id!==run) return;
  if (reveal && (!sampleVisible.value || currentSample.value?.id !== row.id)) return;
  if (detail.id !== row.id || detail.run_id !== run || row.run_id !== run) {
    ElMessage.error("样本与当前报告不一致，已阻止打开，请刷新后重试。");
    return;
  }
  currentSample.value = detail;
  revealed.value = reveal;
  // docs/plans/53 修复 4：复用历史复核——当前结论优先；无当前结论但存在 prior_review 时预填历史结论与备注；
  // 旧值 approved 只能作为历史展示，不得造成 radio 非法选中值；预填只是本地表单，不落库。
  const currentStatus = detail.human_review_status || "";
  const prior = detail.prior_review || null;
  let status = "";
  let note = detail.human_review_note || "";
  let hint = "";
  if (currentStatus && VALID_REVIEW_STATUSES.includes(currentStatus)) {
    status = currentStatus;
    note = detail.human_review_note || "";
  } else if (currentStatus) {
    // 旧词表结论（如 approved）：仅历史展示，要求重新选择
    status = "";
    note = detail.human_review_note || "";
    hint = `该样本此前结论为「${humanReviewStatusLabel(currentStatus)}」（历史词表），请重新选择结论后保存。`;
  } else if (!isBlind(detail) && prior && detail.prior_review_compatible && VALID_REVIEW_STATUSES.includes(prior.status)) {
    status = prior.status;
    note = note || prior.note || "";
    hint = "已预填此前评测结论，可直接保存或重新选择。";
  } else if (prior) {
    status = "";
    hint = "";
  }
  reviewForm.value = {
    human_review_status: status,
    note,
    duration_minutes: detail.human_review_minutes ?? null,
  };
  reviewPrefillHint.value = hint;
  savedReview.value = JSON.stringify(reviewForm.value);
  sampleVisible.value = true;
  await nextTick();
  evidenceTop.value?.closest(".el-drawer__body")?.scrollTo({top:0});
  syncLocation();
}

const judgeFindings = computed(() => {
  const judge = currentSample.value?.judge_results;
  if (!judge || judge.status !== "ok") return [];
  return judge.findings || [];
});

async function submitReview(next = false, goToSource = false) {
  if (!currentSample.value || !currentRun.value || !reviewForm.value.human_review_status || reviewSaving.value) return;
  const run=currentRun.value.id; const sample=currentSample.value.id;
  const submitted={...reviewForm.value};
  const index = samples.value.findIndex(item => item.id === sample);
  const following = index >= 0 ? samples.value[index + 1] : undefined;
  reviewSaving.value=true;
  try {
    const updated=await reviewEvaluationSample(run,sample,{human_review_status:submitted.human_review_status,note:submitted.note,duration_minutes:submitted.duration_minutes ?? undefined});
    if (currentRun.value?.id!==run || currentSample.value?.id!==sample) return;
    if (updated.id !== sample || updated.run_id !== run || updated.human_review_status !== submitted.human_review_status) {
      ElMessage.error("没有收到对应样本的复核确认，请重新核对，已保留草稿。");
      return;
    }
    currentSample.value={...currentSample.value,...updated}; savedReview.value=JSON.stringify(submitted); reviewPrefillHint.value="";
    const [loaded] = await Promise.all([loadSamples(),refreshReport()]);
    if (!loaded) {
      ElMessage.warning("复核已保存，但样本刷新失败，请重新加载后继续。");
      return;
    }
    pendingHistory.value[run] = reviewSummary.value.pending;
    pendingOverview.value[run] = reviewSummary.value.pending;
    // 复核可能改变待办总量及下一份报告，回概览时再读同一项目下的完整汇总。
    work.value = undefined;
    basisHistory.value[run] = basisOverview.value[run] = unknownToReview.value;
    ElMessage.success("复核已保存，正式资产未改变");
    reviewSaving.value=false;
    if (goToSource) { await openSourceAsset(); return; }
    if (!next && !samples.value.length && samplePage.value > 1) {
      samplePage.value = Math.max(1, Math.ceil(sampleTotal.value / sampleSize.value));
      await requestSamples();
    }
    if (next) {
      let target = samples.value.find(item => item.id === following?.id);
      // 筛选中保存后本条可能会移出列表，后一页首条会补到原位置。
      if (!target && index >= 0 && !samples.value.some(item=>item.id === sample)) target = samples.value[index];
      if (!target && samplePage.value * sampleSize.value < sampleTotal.value) {
        samplePage.value++;
        if (!(await loadSamples())) return;
        target = samples.value[0];
      }
      if (target && target.id !== sample) await openSample(target);
      else {sampleVisible.value=false;ElMessage.info("当前筛选范围已到最后一条，可返回报告继续查看。");syncLocation();}
    }
  } catch { /* 请求拦截器显示失败，保留草稿 */ }
  finally {reviewSaving.value=false;}
}

// ---------------- docs/17 阶段三：金标数据集

const datasets = ref<EvaluationDatasetListItem[]>([]);
const currentAvailability = computed(() => datasets.value.find(d => d.id === currentDataset.value?.id));
const datasetsLoading = ref(false);
const datasetVisible = ref(false);
const currentDataset = ref<EvaluationDatasetDetail | null>(null);
async function openDataset(row: EvaluationDataset) {
  const seq=++datasetDetailSeq;const scope=scopeSeq;
  const [detail]=await Promise.all([getEvaluationDataset(row.id), loadDatasets()]);
  if (seq!==datasetDetailSeq || scope!==scopeSeq) return;
  currentDataset.value=detail;datasetVisible.value=true;
}

watch(projectId, () => {
  reportError.value = "";
  scopeSeq++; reportSeq++; datasetDetailSeq++; stopPolling(); clearSampleContext();
  datasetVisible.value=false;currentDataset.value=null;
  runsPage.value=1; runsSize.value=20; runs.value=[]; overviewRuns.value=[]; datasets.value=[]; currentRun.value=null; samples.value=[]; sampleVisible.value=false;
  work.value = undefined;
  overviewRunsTotal.value=0;overviewTotalSamples.value=0;pendingOverview.value={};pendingHistory.value={};basisOverview.value={};basisHistory.value={};resetRunFilters();runsListTotal.value=0;
  if (scopeReady && !restoringRoute) void refreshScope();
});
watch(activeTab, (tab) => {
  if (!scopeReady || restoringRoute) return;
  if (tab === "overview") void loadOverview();
  if (tab === "tasks") void loadRuns();
  if (tab === "datasets" || tab === "sampling") void loadDatasets();
  syncLocation();
});
watch([sampleFilter, issueFilter, reviewFilter, sampleQuery, basisFilter], () => {
  if (!restoringRoute) samplePage.value = 1;
  if (!restoringRoute) {void requestSamples();syncLocation();}
});
function locationQuery() {
  const report = activeTab.value === "report";
  return patchQuery(route.query, {
    project_id: String(projectId.value || 0), tab: activeTab.value,
    ...taskListQuery({
      query: runSearch.value, status: runStatus.value, source: runSource.value,
      pending: pendingOnly.value, page: runsPage.value, size: runsSize.value,
    }),
    run_id: report && currentRun.value ? String(currentRun.value.id) : null,
    from_tab: report && reportOrigin.value === "sampling" ? "sampling" : null,
    sample_id: report && sampleVisible.value && currentSample.value ? String(currentSample.value.id) : null,
    basis: report ? basisFilter.value : null, sample_q: report ? sampleQuery.value : null,
    issue: report ? issueFilter.value : null, review: report ? reviewFilter.value : null,
    result: report ? sampleFilter.value : null,
    sample_page: report && samplePage.value > 1 ? String(samplePage.value) : null,
  });
}

function syncLocation() {
  if (!scopeReady || restoringRoute || initialLoading.value) return;
  const query = locationQuery();
  if (queryEquals(route.query, query)) return;
  // 进入报告需要独立的历史记录，打字、筛选与翻页只更新当前位置。
  const changedPage = (route.query.tab || "overview") !== query.tab ||
    (query.tab === "report" && route.query.run_id !== query.run_id);
  if (changedPage) void router.push({query});
  else void router.replace({query});
}
let routeSeq=0;
let restoredScope: number | undefined;
async function restoreRoute(initial = false) {
  if (!scopeReady) return;
  const seq=++routeSeq;
  const query={...route.query};
  const scope=Number(query.project_id || 0);
  restoringRoute=true;
  try {
    await nextTick();
    if (seq!==routeSeq) return;
    window.clearTimeout(runTimer);
    window.clearTimeout(queryDelay);
    const list = readTaskList(query);
    runSearch.value = list.query;
    runStatus.value = list.status;
    runSource.value = list.source;
    pendingOnly.value = list.pending;
    runsSize.value = list.size;
    runsPage.value = list.page;
    reportOrigin.value = query.from_tab === "sampling" ? "sampling" : "tasks";
    const tab=String(query.tab || 'overview');
    activeTab.value=['overview','tasks','datasets','sampling','report'].includes(tab) ? tab : 'overview';
    basisFilter.value=["explicit","inferred","unknown"].includes(String(query.basis)) ? String(query.basis) : "";
    sampleSearch.value=sampleQuery.value=typeof query.sample_q==='string'?query.sample_q:'';
    issueFilter.value=typeof query.issue==='string'?query.issue:'';
    reviewFilter.value=['pending','reviewed','unreviewed','needs_info'].includes(String(query.review))?String(query.review):'';
    sampleFilter.value=['passed','failed','needs_review','skipped'].includes(String(query.result))?String(query.result):'';
    samplePage.value=Math.max(1,Math.floor(Number(query.sample_page)||1));
    await nextTick();
    if (seq!==routeSeq) return;
    if (initial || scope !== restoredScope) await refreshScope();
    else if (activeTab.value === "tasks") await loadRuns();
    else if (activeTab.value === "overview") await loadOverview();
    else if (activeTab.value !== "report") await loadDatasets();
    if (seq !== routeSeq) return;
    restoredScope = scope;
    const id=Number(query.run_id);
    if (activeTab.value === "report" && (!Number.isSafeInteger(id) || id <= 0)) {
      clearSampleContext();
      currentRun.value = null;
      sampleVisible.value = false;
      reportError.value = "报告编号无效，请从评测记录重新打开。";
      return;
    }
    if (activeTab.value === "report") {
      reportError.value = "";
      if (currentRun.value?.id!==id) {
        reportSeq++;
        clearSampleContext();
        currentRun.value=null;issueDistribution.value={};
        const report=await getEvaluationReport(id);
        if (seq!==routeSeq || scope!==(projectId.value || 0)) return;
        if (!reportMatchesScope(report, id) || (scope>0 && report.project_id!==scope) || (scope===-1 && report.project_id!==null)) {reportError.value='该报告不在当前项目范围内，请切换项目或返回评测记录。';currentRun.value=null;sampleVisible.value=false;return;}
        currentRun.value=report;issueDistribution.value=report.issue_distribution || {};
        if (report.status === "running") void startPolling(report.id);
      }
      const loaded = await requestSamples();
      if (!loaded || seq!==routeSeq) return;
      const sampleId = Number(query.sample_id);
      if (typeof query.sample_id === "string" && String(sampleId) === query.sample_id &&
          Number.isSafeInteger(sampleId) && sampleId > 0) {
        if (currentSample.value?.id!==sampleId || !sampleVisible.value) {
          const sample=await getEvaluationSample(id,sampleId);
          if (seq !== routeSeq) return;
          if (sample.id !== sampleId || sample.run_id !== id) throw new Error("评测样本与链接不一致");
          await openSample(sample);
        }
      } else {
        sampleVisible.value = false;
        if (query.sample_id !== undefined) reportError.value = "样本编号无效，已保留报告和原筛选。";
      }
    } else sampleVisible.value=false;
  } catch {
    if (seq === routeSeq) {
      if (activeTab.value === "report") {
        sampleVisible.value = false;
        currentSample.value = null;
        reportError.value = currentRun.value
          ? "未能打开该样本，已保留报告和原筛选，请在列表重新查找。"
          : "无法打开该报告，请返回评测记录重新选择。";
      } else pageError.value = "无法打开该评测记录，请重新加载。";
    }
  }
  finally {
    if (seq === routeSeq) {
      restoringRoute = false;
      if (runsPage.value !== readTaskList(query).page && !pageError.value) {
        void router.replace({query: locationQuery()});
      }
    }
  }
}
watch(() => route.query, () => {
  if (scopeReady && !queryEquals(route.query, locationQuery())) void restoreRoute();
});
watch(samplePage, () => {if(!restoringRoute) syncLocation();});
function onProjectRequested(value: number | null) {
  // 组件在路由变更前先发出选择；未保存草稿由路由守卫保护，批准后再接受新范围。
  if (!reviewSaving.value && !reviewDirty.value) projectId.value=value;
}
async function allowDiscardReview() {
  if (reviewSaving.value) {ElMessage.info("正在保存复核，请稍候再离开。");return false;}
  if (!reviewDirty.value) return true;
  try {await ElMessageBox.confirm('复核内容尚未保存，离开将丢弃本次修改。','尚未保存',{confirmButtonText:'放弃修改并离开',cancelButtonText:'继续复核',type:'warning'});savedReview.value=JSON.stringify(reviewForm.value);return true;} catch {return false;}
}
async function beforeTabLeave(next: string) {const allowed=await allowDiscardReview();if(allowed && next!=='report') sampleVisible.value=false;return allowed;}
async function beforeSampleClose(done: () => void) {if(await allowDiscardReview()) {done();sampleVisible.value=false;syncLocation();}}
onBeforeRouteLeave(async () => allowDiscardReview());
onBeforeRouteUpdate(async (to, from) => {
  const changed=['project_id','tab','run_id','sample_id'].some(key=>to.query[key]!==from.query[key]);
  if (changed && !(await allowDiscardReview())) return false;
  if (to.query.project_id !== from.query.project_id) {
    const carried = Object.keys(taskListQuery()).every(key => to.query[key] === from.query[key]);
    const sameRun = to.query.run_id && to.query.run_id === from.query.run_id;
    const query = patchQuery(to.query, {
      ...(carried ? taskListQuery() : {}),
      ...(sameRun ? {tab:"tasks", run_id:null, from_tab:null, sample_id:null, basis:null,
                     sample_q:null, issue:null, review:null, result:null, sample_page:null} : {}),
    });
    if (!queryEquals(to.query, query)) return {path: to.path, query, replace:true};
  }
});
function comparisonLabel(value: string) {return ({improved:'问题减少',regressed:'新增问题',unchanged:'无变化',mixed:'有增有减',not_comparable:'不适合比较'} as Record<string,string>)[value] || value;}
const backToRecheck = computed(() => {
  const id = currentRun.value?.id;
  if (!id || route.query.run_id !== String(id)) return 0;
  return recheckReturnId(router.options.history.state, projectId.value || 0, id);
});
async function openBaseline() {
  if (!comparison.value || !currentRun.value) return;
  const baseline = comparison.value.baseline_run_id;
  const query = patchQuery(locationQuery(), {
    run_id:String(baseline), sample_id:null, basis:null, sample_q:null, issue:null, review:null, result:null, sample_page:null,
  });
  await router.push({query, state:{fromRecheck:currentRun.value.id, toBaseline:baseline}});
}
async function recheckCurrentRun() {
  if (!currentRun.value || rechecking.value || !(await allowDiscardReview())) return;
  const id=currentRun.value.id;
  rechecking.value=true;
  try {
    const preview=await recheckEvaluationRun(id,{dry_run:true});
    if (!("fingerprint" in preview)) return;
    if (currentRun.value?.id !== id || activeTab.value !== "report") return;
    await ElMessageBox.confirm(`复测原报告的 ${preview.target_count} 条样本，其中 ${preview.changed_count} 条快照有变化。${preview.note}`,'确认复测范围',{confirmButtonText:'创建并执行复测',cancelButtonText:'取消',type:'info'});
    if(currentRun.value?.id!==id) return;
    const run=await recheckEvaluationRun(id,{dry_run:false,expected_fingerprint:preview.fingerprint});
    if (!("id" in run)) return;
    await executeEvaluationRun(run.id);
    await openRun(run);
    void loadRuns();
  } catch { /* 取消或请求失败由全局提示；保留当前报告 */ }
  finally {rechecking.value=false;}
}
const emptySampleMessage = computed(() => {
  if (reviewFilter.value === "unreviewed" && basisFilter.value === "unknown" && !unknownToReview.value) {
    return reviewSummary.value.needs_info ? "已核对所有依据不足的样本，仍有问题需要确认" : "依据不足的样本已核对完毕";
  }
  if (reviewFilter.value === "pending" && !reviewSummary.value.pending) return "待处理样本已复核完毕";
  if (reviewFilter.value === "needs_info" && !reviewSummary.value.needs_info) return "已没有待补信息的样本";
  return "当前筛选条件下没有样本结果";
});
function showNeedsInfo() {
  clearSampleFilters();
  reviewFilter.value = "needs_info";
}
function clearSampleFilters() {basisFilter.value='';sampleSearch.value=sampleQuery.value='';sampleFilter.value='';issueFilter.value='';reviewFilter.value='';}
const hasSampleFilters = computed(() => !!(sampleSearch.value || sampleFilter.value || issueFilter.value || reviewFilter.value || basisFilter.value));
function selectReviewFilter(value:string) {
  if (!value) clearSampleFilters();
  else reviewFilter.value = reviewFilter.value === value ? "" : value;
}
function selectIssue(code:string) { issueFilter.value = issueFilter.value === code ? "" : code; }
const assetLabel = computed(() => sampleTargetType.value==="requirement" ? "需求" : sampleTargetType.value==="testpoint" ? "测试点" : "用例");
const assetLocation=computed(() => {
  const sample=currentSample.value;
  if (!sample || sample.run_id !== currentRun.value?.id || hidingAnswer.value) return null;
  const match = /^(case|testpoint|requirement):([1-9][0-9]*)$/.exec(sample.target_ref || "");
  if (!match || !Number.isSafeInteger(Number(match[2]))) return null;
  const [,type,id] = match;
  const project = String(currentRun.value?.project_id ?? -1);
  const query = { project_id:project, eval_from:String(sample.run_id), eval_project:project,
    eval_resume:`${sample.run_id}.${sample.id}`,
    ...carryEvaluationList(locationQuery()) };
  if(type==='case') return {path:'/testcases',query:{...query,case_id:id,case_type:sample.target_snapshot.case_type || 'functional',status:'all'}};
  if(type==='requirement') return {path:'/requirements',query:{...query,requirement_id:id,review_status:'all'}};
  if(type==='testpoint') return {path:'/testpoints',query:{...query,testpoint_id:id,review_status:'all'}};
  return null;
});
async function openSourceAsset() {if(assetLocation.value && await allowDiscardReview()) await router.push(assetLocation.value);}
function goToAssets() {void router.push({path:'/requirements',query:projectId.value && projectId.value>0?{project_id:String(projectId.value)}:{}});}

onUnmounted(() => {
  scopeSeq++;
  window.clearTimeout(runTimer);
  window.clearTimeout(queryDelay);
  routeSeq++;
  reportSeq++;
  sampleSeq++;
  detailSeq++;
  stopPolling();
});
</script>

<style scoped>
.compact-detail {padding:10px 0;border-top:1px solid var(--app-border);overflow-wrap:anywhere}
.compact-detail p {margin:4px 0}
.field-diff {margin:12px 0;padding:12px 14px;border:1px solid var(--app-border);border-radius:8px}
.field-diff h4 {margin:0 0 8px}
.field {display:grid;grid-template-columns:90px 1fr 1fr;gap:12px;align-items:start;font-size:14px;line-height:1.6;overflow-wrap:anywhere}
.field+.field {margin-top:8px;padding-top:8px;border-top:1px solid var(--app-border)}
.field p {margin:0;white-space:pre-line}
.field small {color:var(--app-text-secondary)}
.field div:last-child small {color:var(--el-color-primary)}
.blind {line-height:1.7}
@media(max-width:620px){.field {grid-template-columns:1fr;gap:4px}}
.eval-page {max-width:1580px;margin:0 auto;width:100%;min-width:0}
.welcome,.history {border:1px solid var(--app-border);border-radius:10px;background:var(--app-card-bg)}
.welcome {padding:22px;margin-bottom:18px;line-height:1.6}
.welcome h3,.bar h3 {margin:0;font-size:17px}
.welcome p {margin:6px 0 16px}
.welcome p:last-child {margin:8px 0 0;color:var(--app-text-secondary);font-size:14px}
.resume {display:flex;justify-content:space-between;align-items:center;gap:14px;flex-wrap:wrap}
.bar {display:flex;align-items:center;flex-wrap:wrap;gap:8px 14px;margin-bottom:12px}
.bar .el-button,.record .el-button {margin:0}
.bar strong {font-size:16px}
.bar .muted {margin-right:auto}
.filters .el-input {width:min(315px,100%)}
.filters .el-select {width:150px}
.history {overflow:hidden}
.record {display:grid;grid-template-columns:minmax(220px,1fr) 124px 90px 100px 105px 82px;gap:12px;align-items:center;padding:12px 18px;font-size:14px;line-height:1.55}
.record:not(:first-child) {border-top:1px solid var(--app-border)}
.record.heading {font-size:13px;font-weight:600;color:var(--app-text-secondary);background:var(--app-fill)}
.text-title {background:none;padding:0;border:0;text-align:left;color:var(--app-text-primary);font:inherit;font-weight:600;cursor:pointer;overflow-wrap:anywhere}
.text-title:hover,.change-link {color:var(--el-color-primary)}
.change-link:hover,.change-link:focus-visible {text-decoration:underline}
.meta {font-size:13px;color:var(--app-text-secondary)}
.record .warning {color:var(--el-color-warning-dark-2)}
.record>.el-button {justify-self:start}
.record:not(.heading):hover {background:var(--app-fill)}
@media(max-width:1120px) {
  .record.heading {display:none}
  .record {display:flex;flex-wrap:wrap;gap:6px 14px;padding:12px}
  .record>div {width:100%}
  .record>.el-button {margin-left:auto}
}
@media(max-width:600px) {
  .filters .el-select {flex:1;min-width:108px}
  .welcome {padding:14px}
  .welcome .el-button {margin-left:0;margin-right:8px}
  .bar {gap:8px}
}

.record-no {margin-left:6px;color:var(--el-text-color-regular);font-size:12px;font-weight:400;white-space:nowrap;font-variant-numeric:tabular-nums}
.number-match:not(:empty) {color:var(--el-color-primary);margin-left:6px;font-weight:500}
.record-actions {display:flex;flex-wrap:wrap;align-items:center;gap:4px}
.record-actions .el-button {margin-left:0}
.review-note {display:-webkit-box;overflow:hidden;-webkit-box-orient:vertical;-webkit-line-clamp:2;white-space:normal;overflow-wrap:anywhere;line-height:1.55;color:var(--el-text-color-regular)}
.coverage-warning {color:var(--el-color-warning-dark-2)}
.coverage-note {color:var(--app-text-secondary,var(--el-text-color-regular));line-height:1.5;white-space:normal}
.snapshot {border-bottom:1px solid var(--app-border);padding:14px 6px;line-height:1.65;overflow-wrap:anywhere}
.snapshot summary {cursor:pointer;font-weight:600}
.snapshot pre {white-space:pre-wrap}

.eval-header {display:flex;align-items:center;justify-content:space-between;gap:16px;flex-wrap:wrap;margin-bottom:16px;}
.eval-header h2 {margin:0;font-size:20px;}
.eval-header p {margin:6px 0 0;}
.eval-guide {padding:20px;background:var(--app-card-bg);border:1px solid var(--app-border);border-radius:10px;margin-bottom:18px;}
.eval-guide h3,.review-summary h3 {margin:0 0 12px;font-size:16px;}
.eval-guide-steps {display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:20px;}
.eval-guide-steps p {margin:6px 0 12px;color:var(--app-text-secondary);}
.scope-line,.focus-line {display:flex;align-items:center;flex-wrap:wrap;gap:8px 20px;line-height:1.6}
.scope-line {color:var(--app-text-secondary);font-size:14px;margin-top:8px}
.scope-line b {color:var(--app-text-primary)}
.focus-line {padding-top:8px}
.focus-line strong {font-size:17px}
.focus-line p {margin:0;width:100%;color:var(--el-color-warning-dark-2)}
.help-review {margin-bottom:10px}
.review-summary {margin:14px 0;padding:14px 18px;background:var(--app-card-bg);border:1px solid var(--app-border);border-radius:10px}
.review-summary .bar:last-child {margin-bottom:0}
.choices {gap:8px}
.issue-list {align-items:center}
.issue-list+.issue-list {margin-top:10px}
.issue-list .el-button {margin:0}
.report-summary__title {flex-wrap:wrap}

.review-summary p {line-height:1.7;}
.evidence-grid {display:grid;grid-template-columns:1fr 1fr;gap:18px;}.evidence-grid section {min-width:0;}.evidence-source {padding:12px;background:var(--app-fill);border-radius:8px;}.evidence-text {white-space:pre-wrap;overflow-wrap:anywhere;line-height:1.7;max-height:300px;overflow:auto;}.comparison-panel {margin-top:16px;padding:16px;background:var(--app-fill);border-radius:8px;}
@media(max-width:900px) {.evidence-grid {grid-template-columns:1fr;}}
.report-advanced {margin-top:20px;}
.create-advanced {width:100%;margin:10px 0;}
.purpose-options {margin:0 0 18px;}
.ai-signal {color:var(--el-color-warning-dark-2);}
.eval-page :deep(.el-dialog .el-form-item__content) {min-width:0;}
.eval-page :deep(.review-drawer .el-radio-group) {display:flex;flex-wrap:wrap;gap:6px;}
@media(max-width:760px) {.eval-guide-steps {grid-template-columns:1fr;gap:4px;}.eval-header {display:block;}.eval-header .toolbar {margin-top:12px;}.eval-page :deep(.el-form-item) {flex-wrap:wrap;}}

/* 评测报告页头：任务名 + 状态，下列评测对象/来源/样本等关键口径 */
.report-summary {
  padding: 16px 20px;
  background: var(--app-card-bg);
  border: 1px solid var(--app-border);
  border-radius: var(--radius-lg);
  box-shadow: var(--shadow-sm);
}

.report-summary__title {
  display: flex;
  align-items: center;
  gap: 10px;
  min-width: 0;
}

.report-summary__label {
  flex: none;
  font-size: 13px;
  color: var(--app-text-secondary);
}

.report-summary__name {
  font-size: 15px;
  font-weight: 600;
  color: var(--app-text-primary);
  overflow-wrap: anywhere;
}

.summary-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(150px, 1fr));
  gap: 8px;
  margin-top: 12px;
}

.summary-grid--compact {
  grid-template-columns: repeat(auto-fit, minmax(120px, 1fr));
  margin-top: 0;
}

.summary-item {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: 8px 12px;
  background: var(--app-fill);
  border: 1px solid var(--app-border-light);
  border-radius: var(--radius-md);
}

.summary-item__label {
  font-size: 12px;
  /* F2：summary-item 为 #f9fafb 浅底，secondary 在其上 5.56:1（原 muted 2.45:1） */
  color: var(--app-text-secondary);
}

.summary-item__value {
  font-size: 14px;
  font-weight: 500;
  color: var(--app-text-primary);
  overflow-wrap: anywhere;
}

.section-title {
  margin: 20px 0 10px;
  font-size: 15px;
  font-weight: 600;
  color: var(--app-text-primary);
}

.issue-list {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.issue-tag__count {
  margin-left: 6px;
  font-weight: 600;
  font-variant-numeric: tabular-nums;
}

.sample-detail :deep(.el-descriptions__label) {
  width: 96px;
}
.rule-check { display:flex; align-items:baseline; justify-content:space-between; gap:10px; font-size:14px; padding-block:5px; }
.rule-issues { font-size:13px; color:var(--el-color-danger-dark-2); margin:0 0 5px; overflow-wrap:anywhere; }
.review-footer { display:flex; flex-wrap:wrap; align-items:center; justify-content:flex-end; gap:8px 16px; }
.review-footer .toolbar { margin:0; }
.review-feedback {margin-right:auto;text-align:left;line-height:1.5;font-size:13px}
.eval-page :deep(.el-pagination) { flex-wrap:wrap; row-gap:8px; }
@media(max-width:900px) {
  .eval-page .toolbar > .el-button { margin-inline-start:0; }
  .eval-header .toolbar { gap:8px; }
  .eval-overview-metrics :deep(.el-card__body) { padding:12px 8px; }
  .eval-overview-metrics :deep(.el-statistic__head) { font-size:12px; }
  .eval-list { border:1px solid var(--app-border); border-radius:var(--radius-lg); }
  .eval-list :deep(td.el-table__cell) { padding:12px 6px 6px; }
  .eval-list .el-button { min-height:36px; font-size:14px; padding-inline:0; }
  .eval-row { display:grid; gap:6px; overflow-wrap:anywhere; word-break:normal; }
  .eval-row__title { display:flex; justify-content:space-between; align-items:baseline; gap:12px; font-size:15px; line-height:1.5; color:var(--app-text-primary); }
  .eval-row__title strong { min-width:0; }
  .eval-row__title strong span { color:var(--app-text-secondary); font-size:13px; font-weight:500; margin-right:3px; }
  .eval-row__fields { display:flex; flex-wrap:wrap; gap:2px 12px; color:var(--app-text-secondary); font-size:13px; }
  .eval-guide { padding:16px; }
  .eval-page :deep(.el-tabs__item) { padding-inline:12px; }
  .report-summary { padding:14px; }
  .summary-grid { grid-template-columns:repeat(2,minmax(0,1fr)); }
  .summary-item { padding-inline:8px; overflow-wrap:anywhere; }
  .review-footer { justify-content:flex-start; text-align:left; }
  .eval-page :deep(.el-radio__label) { white-space:normal; }
  .eval-page :deep(.el-dialog__footer) { display:flex; align-items:center; justify-content:flex-end; gap:8px; flex-wrap:wrap; }
  .eval-page :deep(.el-dialog__footer .el-button) { margin:0; padding-inline:10px; }
  .eval-page :deep(.el-form-item__label) { margin-block-end:4px; }
  .eval-page :deep(.el-radio-button__inner) { padding-inline:8px; }
  .eval-page :deep(.el-radio) { margin-right:10px; }
}
</style>
