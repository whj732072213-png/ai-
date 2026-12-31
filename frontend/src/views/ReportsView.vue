<template>
  <div class="page coverage-report">
    <QualityFlow v-model:project="projectId" @ready="onProjectsReady">
      <el-select
        v-model="module"
        class="module-select"
        placeholder="全部模块"
        filterable
        clearable
        :disabled="moduleOptions.length === 0"
        aria-label="按模块筛选"
      >
        <el-option v-for="name in moduleOptions" :key="name" :label="name" :value="name" />
      </el-select>
      <el-button :loading="loading" @click="load()">
        <el-icon><Refresh /></el-icon>
        刷新
      </el-button>
      <ChangeReview ref="changeReview" @closed="testingDelivery?.refresh()" :requirements="reviewRequirements" :key="projectId" :project="activeProject" />
      <CandidateReview ref="candidateReview" @closed="testingDelivery?.refresh()" :project-id="projectId" />
      <TestingDelivery ref="testingDelivery" :key="'delivery-'+projectId" :project="activeProject"
        @sheet="id=>changeReview?.openWorksheet(id)" @candidate="candidateReview?.open()" />
      <RefundReview :key="projectId" />
    </QualityFlow>
    <ReviewReturn v-if="fromQuality && !traceVisible" />
    <p v-if="resumeNote" class="resume-note" role="status">{{ resumeNote }}</p>
    <el-alert v-if="loadError" type="error" :closable="false" show-icon :title="`报告加载失败：${loadError}`" style="margin-bottom: 12px">
      <el-button size="small" @click="load()">重试</el-button>
    </el-alert>

    <template v-if="data">
      <template v-if="summary.requirements > 0">
        <section class="overview-card" aria-labelledby="coverage-conclusion">
          <div class="overview-top">
            <div class="overview-copy">
              <div class="eyebrow">{{ scopeLabel }}<span v-if="narrow"> · 共 {{ summary.requirements }} 条需求<span v-if="staleCount">（含已失效 {{ staleCount }} 条）</span></span></div>
              <div class="conclusion-line">
                <h2 id="coverage-conclusion" class="conclusion-title">{{ conclusionTitle }}</h2>
                <span v-if="mainGap" class="gap-pill">
                  <el-icon><Warning /></el-icon>
                  设计缺口：{{ mainGap.from.label }} → {{ mainGap.to.label }}
                </span>
                <span v-else-if="everyRequirementCovered && !risk && !hasReviewWork" class="gap-pill gap-ok">
                  <el-icon><CircleCheck /></el-icon>
                  每条需求都有已审用例
                </span>
              </div>
              <p v-if="!narrow" class="conclusion-desc">{{ conclusionDesc }}</p>
              <div class="design-open" v-if="hasReviewWork">
                <strong>未审（含草稿）</strong>
                <span>测试点 {{ formatCount(summary.unreviewed_points) }} 个</span>
                <span>用例 {{ formatCount(summary.unreviewed_cases) }} 条</span>
                <router-link v-if="reviewLink && nextStep" :to="reviewLink.to">{{ reviewLink.label }}</router-link>
              </div>
            </div>
            <div v-if="!narrow" class="overview-total">
              <span class="total-label">需求总数</span>
              <strong class="total-number">{{ formatCount(summary.requirements) }}</strong>
              <span v-if="staleCount > 0" class="total-note">含已失效 {{ formatCount(staleCount) }} 条</span>
            </div>
          </div>

          <div class="next-step" role="status">
            <div class="next-copy">
              <span class="next-eyebrow"><el-icon><Promotion /></el-icon>建议下一步</span>
              <span class="next-text" :title="nextStep?.text">{{ nextStep?.text || (reviewLink
                ? "覆盖已有通过证据，仍有测试设计待复核。"
                : "请结合本次测试报告核对版本和环境，也可以查看 AI 生成质量。") }}</span>
            </div>
            <div class="next-actions">
              <el-button v-if="risk" plain size="small" @click="selectStateFromPanel(risk)">
                查看{{ stateLabel(risk) }}（{{ formatCount(summary[risk]) }}）
              </el-button>
              <el-button v-if="nextStep" type="primary" size="small" @click="startWork(nextStep.row)">
                {{ nextStep.label }}
              </el-button>
              <el-button v-else-if="reviewLink" type="primary" size="small" @click="goPath(reviewLink.to)">
                {{ reviewLink.label }}
              </el-button>
              <el-button v-else-if="projectId!==-1" type="primary" size="small" @click="goPath(projectRoute('/evaluations'))">
                去 AI 评测中心
              </el-button>
            </div>
          </div>

          <details class="analysis">
            <summary>测试设计链与覆盖分布<span>有已审用例 {{ summary.with_approved_case }} · 有执行记录 {{ summary.executed }} · 通过 {{ summary.passed }}</span></summary>
            <div class="flow-head">
              <span class="flow-title">测试设计链</span>
              <span class="flow-hint">按需求计数，每条需求在每一步只算一次。</span>
            </div>
            <div class="coverage-flow" role="list" aria-label="测试设计链：需求 → 有测试点 → 有用例 → 已审用例">
              <template v-for="(stage, index) in designStages" :key="stage.key">
                <div class="stage-node" :class="{ 'is-gap': mainGap?.to.key === stage.key }" role="listitem">
                  <div class="stage-icon" aria-hidden="true">
                    <el-icon><component :is="DESIGN_STAGE_ICONS[stage.key]" /></el-icon>
                  </div>
                  <div class="stage-main">
                    <div class="stage-label">{{ stage.label }}</div>
                    <div class="stage-value">
                      {{ formatCount(stage.value) }}
                      <span v-if="index > 0" class="stage-rate">{{ coverageRate(stage.value, summary.requirements) }}</span>
                    </div>
                  </div>
                </div>
                <el-icon v-if="index < designStages.length - 1" class="flow-arrow" aria-hidden="true"><ArrowRight /></el-icon>
              </template>
            </div>

            <div class="asset-totals">
              关联资产总量：测试点 {{ formatCount(summary.testpoints) }} · 用例 {{ formatCount(summary.api_cases + summary.functional_cases) }}（功能
              {{ formatCount(summary.functional_cases) }} / 接口 {{ formatCount(summary.api_cases) }}）· Web 场景
              {{ formatCount(summary.scenarios) }}
            </div>
            <div class="execution-facts" aria-label="执行事实">
              <span class="execution-label">执行事实</span>
              <span class="exec-item">有场景需求 <b>{{ formatCount(summary.with_scenario) }}</b><small>（已审 {{ formatCount(summary.with_approved_scenario) }}）</small></span>
              <span class="exec-item">有运行记录 <b>{{ formatCount(summary.executed) }}</b></span>
              <span class="exec-item is-success">检查通过 <b>{{ formatCount(summary.passed) }}</b></span>
              <span class="exec-item is-danger">失败 / 部分 <b>{{ formatCount(summary.failed) }} / {{ formatCount(summary.partial) }}</b></span>
              <span class="exec-item">证据不足 <b>{{ formatCount(summary.insufficient) }}</b></span>
              <span class="exec-item">复跑待复核 <b>{{ formatCount(summary.needs_review) }}</b></span>
              <span class="exec-item">未执行 <b>{{ formatCount(summary.not_executed) }}</b></span>
            </div>

            <div class="report-panels">
              <section class="panel status-panel" aria-labelledby="state-panel-title">
                <header class="panel-head">
                  <div>
                    <div class="panel-title-row">
                      <h3 id="state-panel-title">覆盖状态分布</h3>
                      <el-tooltip
                        placement="top"
                        content="只统计当前已审接口用例、启用的已审 Web 场景和缺少场景的已审功能用例。缺少同版结果、内容断言或清理记录时需补证。复跑通过仍保留原失败。"
                      >
                        <el-icon class="panel-info" aria-label="覆盖状态定义"><InfoFilled /></el-icon>
                      </el-tooltip>
                    </div>
                    <span class="panel-sub">当前范围的需求按最远覆盖状态分组</span>
                  </div>
                  <span class="panel-hint">点击状态筛选明细</span>
                </header>
                <div class="state-bar" role="img" :aria-label="stateBarAria">
                  <span
                    v-for="state in stateSummary"
                    :key="state.key"
                    class="state-bar-seg"
                    :class="`tone-${state.tone}`"
                    :style="{ flexGrow: state.count }"
                    :title="`${state.label} ${formatCount(state.count)} 条`"
                  ></span>
                </div>
                <div class="state-legend">
                  <button
                    v-for="state in stateSummary"
                    :key="state.key"
                    type="button"
                    class="state-legend-item"
                    :class="{ active: statusFilter === state.key }"
                    :aria-pressed="statusFilter === state.key"
                    :title="`筛选「${state.label}」`"
                    @click="selectStateFromPanel(state.key)"
                  >
                    <span class="state-dot" :class="`tone-${state.tone}`"></span>
                    <span class="state-name">{{ state.label }}</span>
                    <span class="state-count">{{ formatCount(state.count) }}</span>
                  </button>
                </div>
                <p class="panel-note">无用例（未覆盖）<strong>{{ formatCount(summary.uncovered) }}</strong> 条；有已审可用用例但未执行 {{ formatCount(summary.not_executed) }} 条。</p>
              </section>

              <section class="panel module-panel" aria-labelledby="module-panel-title">
                <header class="panel-head">
                  <div>
                    <h3 id="module-panel-title">缺口最多模块</h3>
                    <span class="panel-sub">按无用例（未覆盖）需求数排序</span>
                  </div>
                  <span v-if="moduleGapTop.length" class="panel-hint">点击模块筛选</span>
                </header>
                <div v-if="moduleGapTop.length" class="module-gaps">
                  <button
                    v-for="item in moduleGapTop"
                    :key="item.name"
                    type="button"
                    class="module-gap"
                    :class="{ active: module === item.name }"
                    :aria-label="`按模块「${item.name}」筛选：未覆盖 ${item.uncovered} 条`"
                    @click="selectModule(item.name)"
                  >
                    <span class="module-name" :title="item.name">{{ item.name }}</span>
                    <span class="module-bar" aria-hidden="true"><span :style="{ width: `${(item.uncovered / moduleGapMax) * 100}%` }"></span></span>
                    <span class="module-count">{{ formatCount(item.uncovered) }}</span>
                  </button>
                </div>
                <p v-if="unassignedGap" class="panel-note">未分模块的需求中有 <strong>{{ unassignedGap }}</strong> 条无用例，详见下方需求明细。</p>
                <p v-else-if="!summary.uncovered" class="panel-empty">当前范围内没有未覆盖需求。</p>
                <p v-if="moduleGaps.length" class="module-foot">
                  共 {{ formatCount(moduleGaps.length) }} 个模块有缺口<template v-if="moduleGapMore > 0">，上方显示前 {{ moduleGapTop.length }} 个</template>
                </p>
              </section>
            </div>

          </details>
        </section>

        <section ref="detailRef" tabindex="-1" class="detail-card" aria-labelledby="detail-title">
          <header class="detail-head">
            <div class="detail-title-row">
              <h3 id="detail-title">需求明细</h3>
              <span class="detail-count" aria-live="polite">{{ detailCountText }}<template v-if="page>1"> · 第 {{ page }} 页</template></span>
              <span v-if="hasDetailFilter" class="detail-filter-note">明细筛选只影响下方列表，上方仍显示当前项目和模块的统计。</span>
              <el-button v-if="keyword || statusFilter !== 'all'" link type="primary" size="small" @click="clearDetailFilters">清除明细筛选</el-button>
              <div class="continue-actions">
                <ReviewChecklist v-if="filteredItems.length" :prepare="prepareChecklist" />
                <el-button v-if="startGap" size="small" type="primary" plain @click="moveTo(startGap.requirement.id)">
                  逐条核对缺口（{{ gaps.length }}）</el-button>
              </div>
            </div>
            <div class="detail-filters">
              <div class="status-tabs" role="tablist" aria-label="按覆盖状态筛选">
                <button
                  v-for="tab in detailTabs"
                  :key="tab.key"
                  type="button"
                  role="tab"
                  class="status-tab"
                  :class="{ active: statusFilter === tab.key }"
                  :aria-selected="statusFilter === tab.key"
                  @click="setStatusFilter(tab.key)"
                >
                  <span v-if="tab.key !== 'all'" class="state-dot" :class="`tone-${tab.tone}`"></span>
                  {{ tab.label }}
                  <span class="tab-count">{{ formatCount(tab.count) }}</span>
                </button>
              </div>
              <el-input v-model="keyword" class="keyword-input" placeholder="搜索需求标题或编号" clearable :prefix-icon="Search" aria-label="搜索需求标题或编号" />
            </div>
          </header>

          <div v-if="narrow && pagedItems.length" class="coverage-table compact-coverage">
            <article v-for="row in pagedItems" :key="row.requirement.id" :class="{returned:traceId===row.requirement.id}" :data-req="row.requirement.id">
              <div class="trace-top">
                <span class="priority-pill" :class="priorityClass(row.requirement.priority)">{{ row.requirement.priority }}</span>
                <span class="req-title">{{ row.requirement.title }}</span>
              </div>
              <div class="req-meta">
                <span>需求编号 {{ row.requirement.id }}</span>
                <span>{{ row.requirement.module_name || "未分模块" }}</span>
                <span>需求复核 · {{ reviewLabel(row.requirement.review_status) }}</span>
                <span v-if="row.requirement.stale" class="stale-chip">已失效</span>
              </div>
              <div class="chain-cell">
                <span>测试点 {{ row.counts.testpoints }}</span>
                <span>用例 {{ row.counts.cases }}</span>
                <span>已审用例 {{ row.counts.approved_cases }}</span>
                <span v-if="row.counts.unreviewed_points" class="open-count">未审测试点 {{ row.counts.unreviewed_points }}</span>
                <span v-if="row.counts.unreviewed_cases" class="open-count">未审用例 {{ row.counts.unreviewed_cases }}</span>
                <span>场景 {{ row.counts.scenarios }}</span>
              </div>
              <div class="trace-top">
                <span class="coverage-chip" :class="`tone-${stateTone(row.coverage_state)}`">{{ stateLabel(row.coverage_state) }}</span>
                <el-button v-if="row.coverage_state!=='passed'" type="primary" plain size="small" @click="startWork(row)">
                  {{ coverageAction(row) }}</el-button>
                <span v-if="row.evidence?.total" class="exec-line">检查通过 {{ row.evidence.passed }}/{{ row.evidence.total }}</span>
                <el-button v-if="activeProject && row.requirement.project_id === activeProject.id && !loading"
                  link type="primary" size="small" :aria-label="`为需求编号 ${row.requirement.id}「${row.requirement.title}」选例`"
                  @click="changeReview?.open(row.requirement)">选例</el-button>
                <el-button link type="primary" :aria-label="`查看「${row.requirement.title}」的追溯链路`" @click="openTrace(row.requirement.id)">
                  追溯 <el-icon><ArrowRight /></el-icon>
                </el-button>
              </div>
              <span v-if="row.last_execution" class="exec-line">历史结果 · {{ row.last_execution.kind === "api" ? "API" : "Web" }} · {{ execLabel(row.last_execution.status) }}</span>
            </article>
          </div>
          <el-table v-else-if="pagedItems.length" :data="pagedItems" :row-class-name="returned" v-loading="loading" class="coverage-table" size="small">
            <el-table-column label="需求" min-width="280">
              <template #default="{ row }">
                <div class="req-cell">
                  <span class="req-title" :title="row.requirement.title">{{ row.requirement.title }}</span>
                  <div class="req-meta">
                    <span>需求编号 {{ row.requirement.id }}</span>
                    <span class="req-module">{{ row.requirement.module_name || "未分模块" }}</span>
                    <span class="meta-sep" aria-hidden="true">·</span>
                    <span class="priority-pill" :class="priorityClass(row.requirement.priority)">{{ row.requirement.priority }}</span>
                    <span class="meta-sep" aria-hidden="true">·</span>
                    <span>需求复核：{{ reviewLabel(row.requirement.review_status) }}</span>
                    <span v-if="row.requirement.stale" class="stale-chip">已失效</span>
                  </div>
                </div>
              </template>
            </el-table-column>
            <el-table-column label="覆盖链路" min-width="240">
              <template #default="{ row }">
                <div class="chain-cell">
                  <span class="chain-item" :class="{ zero: row.counts.testpoints === 0 }">测试点 <b>{{ formatCount(row.counts.testpoints) }}</b></span>
                  <span class="chain-item" :class="{ zero: row.counts.cases === 0 }" :title="`功能 ${row.counts.functional_cases} / 接口 ${row.counts.api_cases}`">用例 <b>{{ formatCount(row.counts.cases) }}</b></span>
                  <span class="chain-item" :class="{ zero: row.counts.approved_cases === 0 }">已审用例 <b>{{ formatCount(row.counts.approved_cases) }}</b></span>
                  <span v-if="row.counts.unreviewed_points" class="open-count">未审测试点 {{ formatCount(row.counts.unreviewed_points) }}</span>
                  <span v-if="row.counts.unreviewed_cases" class="open-count">未审用例 {{ formatCount(row.counts.unreviewed_cases) }}</span>
                  <span class="chain-item" :class="{ zero: row.counts.scenarios === 0 }" :title="`已审场景 ${row.counts.approved_scenarios}`">场景 <b>{{ formatCount(row.counts.scenarios) }}</b></span>
                </div>
              </template>
            </el-table-column>
            <el-table-column label="覆盖状态" width="160">
              <template #default="{ row }">
                <div class="status-cell" :data-req="row.requirement.id">
                  <span class="coverage-chip" :class="`tone-${stateTone(row.coverage_state)}`">
                    <span class="state-dot" :class="`tone-${stateTone(row.coverage_state)}`"></span>
                    {{ stateLabel(row.coverage_state) }}
                  </span>
                  <el-button v-if="row.coverage_state!=='passed'" size="small" link type="primary" @click="startWork(row)">
                    {{ coverageAction(row) }} →</el-button>
                  <span v-if="row.evidence?.total" class="exec-line">
                    检查通过 {{ row.evidence.passed }}/{{ row.evidence.total }}
                  </span>
                  <span v-if="row.last_execution" class="exec-line" :title="row.last_execution.finished_at ? `完成时间：${row.last_execution.finished_at}` : ''">
                    历史结果：{{ row.last_execution.kind === "api" ? "API" : "Web" }} · {{ execLabel(row.last_execution.status) }}
                  </span>
                </div>
              </template>
            </el-table-column>
            <el-table-column label="操作" :width="activeProject ? 124 : 76" align="right">
              <template #default="{ row }">
                <el-button v-if="activeProject && row.requirement.project_id === activeProject.id && !loading"
                  link type="primary" size="small" :aria-label="`为需求编号 ${row.requirement.id}「${row.requirement.title}」选例`"
                  @click="changeReview?.open(row.requirement)">选例</el-button>
                <el-button link type="primary" size="small" :aria-label="`查看「${row.requirement.title}」的追溯链路`" @click="openTrace(row.requirement.id)">
                  追溯
                  <el-icon><ArrowRight /></el-icon>
                </el-button>
              </template>
            </el-table-column>
          </el-table>

          <div v-else class="detail-empty">
            <el-empty :image-size="64" :description="detailEmptyText" />
            <el-button v-if="hasDetailFilter" type="primary" plain size="small" @click="clearDetailFilters">清除明细筛选</el-button>
          </div>

          <div v-if="filteredItems.length" class="table-footer">
            <span class="sort-note">失败优先，同状态按优先级、编号排序</span>
            <el-pagination
              :current-page="page"
              @current-change="changeDetailPage"
              :page-size="pageSize"
              :total="filteredItems.length"
              :pager-count="5"
              layout="slot, prev, pager, next"
              aria-label="需求明细分页"
            >
              <PageSizeChoice label="需求明细每页条数" :value="pageSize" @change="onSizeChange" />
            </el-pagination>
          </div>
        </section>
      </template>

      <section v-else class="empty-report">
        <el-icon class="empty-icon"><Document /></el-icon>
        <h3>这个范围还没有需求</h3>
        <p>需求覆盖报告需要先有需求，才能沿着「测试点 → 用例 → Web 场景 → 执行」看覆盖链路。</p>
        <ol class="empty-steps">
          <li>上传一份 PRD / 接口文档</li>
          <li>在「AI 需求分析」里执行分析</li>
          <li>回到这里看覆盖链路，再决定先补哪里</li>
        </ol>
        <div class="empty-actions">
          <el-button type="primary" @click="goPath(projectRoute('/documents', {upload:'1'}))">去上传文档</el-button>
          <el-button @click="goPath(projectRoute('/requirements'))">去 AI 需求分析</el-button>
        </div>
        <p class="empty-hint">也可以调整上方项目或模块筛选，查看另一个范围。</p>
      </section>
    </template>

    <section v-else-if="loading" class="loading-card" role="status">
      <p>正在加载 {{ scopeLabel }} 的报告…</p>
      <el-skeleton :rows="6" animated />
    </section>

    <el-drawer class="review-drawer report-trace" v-model="traceVisible" title="需求追溯" size="min(100vw, max(900px, 72vw))">
      <el-alert v-if="traceError" title="追溯加载失败，请重试" type="error" :closable="false" show-icon>
        <el-button @click="openTrace(traceId)">重试追溯</el-button>
      </el-alert>
      <div v-loading="traceLoading" style="min-height: 110px">
        <template v-if="trace">
          <ReviewReturn v-if="fromQuality" />
          <h3 style="margin-top: 0"><AssetOrigin :coverage-ref="trailKey" kind="requirement" :id="trace.requirement.id" :title="trace.requirement.title" :project-id="trace?.requirement.project_id ?? null" /></h3>
          <CoverageNext v-if="traceItem" :key="trace.requirement.id" :trace="trace" :item="traceItem"
            :active="canWork(traceItem)" :previous="neighbors.previous" :next="neighbors.next"
            :position="neighbors.position" :total="gaps.length" :outside="neighbors.outside"
            @move="moveTo" @go="continueWork" @api="selectApi" @source="openSource" />
          <p class="trace-intro">
            <router-link v-if="traceItem && canWork(traceItem) && trailKey && !fromQuality" class="check-related"
              :to="{path:'/quality',query:{project_id:String(trace.requirement.project_id),coverage_ref:trailKey}}">
              查看这条需求的质量问题</router-link>
            当前检查只采用同版有效证据，未绑定发布构建。
          </p>
          <div v-if="traceEvidence" class="evidence-detail">
            <strong>检查通过 {{ traceEvidence.passed }}/{{ traceEvidence.total }}</strong>
            <span>失败 {{ traceEvidence.failed }} · 缺证 {{ traceEvidence.missing }} · 复跑待复核 {{ traceEvidence.review }}</span>
            <div v-if="retryLinks.length" class="retry-links" aria-label="复跑前的原始记录">
              <span>核对原记录</span>
              <el-button v-for="source in retryLinks" :key="source.kind + source.run_id" type="primary" plain size="small"
                @click="openSource(source)">
                {{ source.kind === "api" ? "接口" : "Web" }} · 编号 {{ source.run_id }}
              </el-button>
            </div>
            <ul v-if="traceEvidence.issues.length">
              <li v-for="(issue, index) in traceEvidence.issues" :key="index">{{ issue }}</li>
            </ul>
          </div>
          <el-descriptions :column="narrow ? 1 : 2" label-width="76px" border size="small" style="margin-bottom: 12px">
            <el-descriptions-item label="模块">{{ trace.requirement.module_name || "-" }}</el-descriptions-item>
            <el-descriptions-item label="优先级">{{ trace.requirement.priority }}</el-descriptions-item>
            <el-descriptions-item label="复核">{{ reviewLabel(trace.requirement.review_status) }}</el-descriptions-item>
            <el-descriptions-item label="状态">{{ trace.requirement.stale ? "已失效" : "生效中" }}</el-descriptions-item>
            <el-descriptions-item label="描述" :span="narrow ? 1 : 2">{{ trace.requirement.description || "-" }}</el-descriptions-item>
          </el-descriptions>

          <h4>测试点（{{ trace.testpoints.length }}）</h4>
          <div v-if="narrow && trace.testpoints.length" class="compact-trace">
            <article v-for="row in trace.testpoints" :key="row.id">
              <strong><AssetOrigin :coverage-ref="trailKey" kind="testpoint" :id="row.id" :title="row.title" :project-id="trace?.requirement.project_id ?? null" /></strong>
              <div class="trace-top">{{ row.priority }} · {{ reviewLabel(row.review_status) }}{{ row.stale ? " · 已失效" : "" }}</div>
            </article>
          </div>
          <el-table v-else-if="trace.testpoints.length" :data="trace.testpoints" size="small" max-height="180">
            <el-table-column label="测试点" min-width="220">
              <template #default="{ row }"><AssetOrigin :coverage-ref="trailKey" kind="testpoint" :id="row.id" :title="row.title" :project-id="trace?.requirement.project_id ?? null" /></template>
            </el-table-column>
            <el-table-column label="复核" width="90">
              <template #default="{ row }">{{ reviewLabel(row.review_status) }}<div v-if="row.stale" class="muted">已失效</div></template>
            </el-table-column>
            <el-table-column prop="priority" label="优先级" width="80" />
          </el-table>
          <p v-else class="trace-empty">还没有测试点：可到「AI 需求分析」对这条需求生成测试点。</p>

          <h4>测试用例（{{ trace.cases.length }}）</h4>
          <div v-if="narrow && trace.cases.length" class="compact-trace">
            <article v-for="row in trace.cases" :key="row.id">
              <strong><AssetOrigin :coverage-ref="trailKey" kind="case" :id="row.id" :title="row.name" :project-id="trace?.requirement.project_id ?? null" /></strong>
              <div class="trace-top">
                <span>{{ row.case_type === "functional" ? "功能" : "接口" }} · {{ reviewLabel(row.status) }}{{ row.stale ? " · 已失效" : "" }}</span>
                <el-button v-if="row.last_execution" link type="primary" @click="goExecution(row.last_execution.execution_id,row.last_execution.result_id,row.id)">单步 {{ execLabel(row.last_execution.status) }} · 编号 {{ row.last_execution.execution_id }}</el-button>
                <span v-else>未执行</span>
              </div>
            </article>
          </div>
          <el-table v-else-if="trace.cases.length" :data="trace.cases" size="small" max-height="220">
            <el-table-column label="用例" min-width="220">
              <template #default="{ row }"><AssetOrigin :coverage-ref="trailKey" kind="case" :id="row.id" :title="row.name" :project-id="trace?.requirement.project_id ?? null" /></template>
            </el-table-column>
            <el-table-column label="类型" width="90">
              <template #default="{ row }">{{ row.case_type === "functional" ? "功能" : "接口" }}</template>
            </el-table-column>
            <el-table-column label="复核" width="90">
              <template #default="{ row }">{{ reviewLabel(row.status) }}<div v-if="row.stale" class="muted">已失效</div></template>
            </el-table-column>
            <el-table-column label="最近 API 执行" width="175">
              <template #default="{ row }">
                <el-button v-if="row.last_execution" link type="primary" @click="goExecution(row.last_execution.execution_id,row.last_execution.result_id,row.id)">
                  {{ execLabel(row.last_execution.status) }} · 编号 {{ row.last_execution.execution_id }}
                </el-button>
                <span v-else class="muted">未执行</span>
              </template>
            </el-table-column>
          </el-table>
          <p v-else class="trace-empty">还没有用例：先复核测试点，再到「测试点管理」生成功能 / 接口用例。</p>

          <h4>浏览器场景（{{ trace.scenarios.length }}）</h4>
          <div v-if="narrow && trace.scenarios.length" class="compact-trace">
            <article v-for="row in trace.scenarios" :key="row.id">
              <strong>{{ row.code }} {{ row.name }}</strong>
              <div class="trace-top">
                <span>{{ reviewLabel(row.review_status) }}</span>
                <el-button v-if="row.last_run" link type="primary" @click="goRun(row.last_run.id, row.id)">历史 {{ execLabel(row.last_run.status) }} · 编号 {{ row.last_run.id }}</el-button>
                <span v-else>未执行</span>
              </div>
            </article>
          </div>
          <el-table v-else-if="trace.scenarios.length" :data="trace.scenarios" size="small" max-height="220">
            <el-table-column prop="code" label="编号" width="150" />
            <el-table-column prop="name" label="场景" min-width="220" />
            <el-table-column label="复核" width="90">
              <template #default="{ row }">{{ reviewLabel(row.review_status) }}</template>
            </el-table-column>
            <el-table-column label="最近执行" width="150">
              <template #default="{ row }">
                <el-button v-if="row.last_run" link type="primary" @click="goRun(row.last_run.id, row.id)">
                  {{ execLabel(row.last_run.status) }} · 编号 {{ row.last_run.id }}
                </el-button>
                <span v-else class="muted">未执行</span>
              </template>
            </el-table-column>
          </el-table>
          <p v-else class="trace-empty">还没有 Web 场景：可在「测试用例管理」对已审功能用例生成浏览器场景草稿。</p>

          <h4>API 执行历史（最近 {{ trace.api_executions.length }} 条步骤结果）</h4>
          <div v-if="narrow && trace.api_executions.length" class="compact-trace">
            <article v-for="(row, index) in trace.api_executions" :key="index">
              <div class="trace-top">
                <strong>执行编号 {{ row.execution_id }}</strong>
                <AssetOrigin :coverage-ref="trailKey" kind="case" :id="row.case_id" :title="traceCaseNames.get(row.case_id)" :project-id="trace?.requirement.project_id ?? null" />
                <el-button link type="primary" @click="goExecution(row.execution_id,row.result_id,row.case_id)">打开</el-button>
              </div>
              <span>{{ execLabel(row.status) }} · {{ row.finished_at ? formatDateTime(row.finished_at) : "未记录完成时间" }}</span>
              <div v-if="row.error_message">{{ row.error_message }}</div>
            </article>
          </div>
          <el-table v-else-if="trace.api_executions.length" :data="trace.api_executions" size="small" max-height="200">
            <el-table-column prop="execution_id" label="执行" width="90" />
            <el-table-column label="用例" min-width="190">
              <template #default="{ row }"><AssetOrigin :coverage-ref="trailKey" kind="case" :id="row.case_id" :title="traceCaseNames.get(row.case_id)" :project-id="trace?.requirement.project_id ?? null" /></template>
            </el-table-column>
            <el-table-column label="结果" width="90">
              <template #default="{ row }">{{ execLabel(row.status) }}</template>
            </el-table-column>
            <el-table-column label="完成时间" width="166">
              <template #default="{ row }">{{ formatDateTime(row.finished_at) }}</template>
            </el-table-column>
            <el-table-column prop="error_message" label="错误" min-width="220" show-overflow-tooltip />
            <el-table-column label="操作" width="90">
              <template #default="{ row }">
                <el-button link type="primary" @click="goExecution(row.execution_id,row.result_id,row.case_id)">打开</el-button>
              </template>
            </el-table-column>
          </el-table>
          <p v-else class="trace-empty">还没有接口执行记录。</p>

          <h4>E2E 执行历史与证据（最近 {{ trace.e2e_runs.length }} 条）</h4>
          <div v-if="narrow && trace.e2e_runs.length" class="compact-trace">
            <article v-for="row in trace.e2e_runs" :key="row.id">
              <div class="trace-top">
                <strong>执行编号 {{ row.id }} · {{ execLabel(row.status) }}</strong>
                <el-button link type="primary" @click="goRun(row.id)">打开</el-button>
              </div>
              <div>通过 {{ row.passed_count }} · 失败 {{ row.failed_count }} · 异常 {{ row.error_count }}</div>
              <div>{{ row.finished_at ? formatDateTime(row.finished_at) : "未记录完成时间" }}</div>
              <a v-for="item in row.artifacts" :key="item.id" :href="item.download_url">
                {{ item.artifact_type === "TRACE" ? "操作回放" : item.artifact_type === "SCREENSHOT" ? "失败截图" : item.artifact_type }}
              </a>
              <span v-if="!row.artifacts.length" class="muted">无失败证据</span>
            </article>
          </div>
          <el-table v-else-if="trace.e2e_runs.length" :data="trace.e2e_runs" size="small" max-height="240">
            <el-table-column prop="id" label="执行" width="80" />
            <el-table-column label="结果" width="90">
              <template #default="{ row }">{{ execLabel(row.status) }}</template>
            </el-table-column>
            <el-table-column label="通过/失败/异常" width="130">
              <template #default="{ row }">{{ row.passed_count }} / {{ row.failed_count }} / {{ row.error_count }}</template>
            </el-table-column>
            <el-table-column label="完成时间" width="166">
              <template #default="{ row }">{{ formatDateTime(row.finished_at) }}</template>
            </el-table-column>
            <el-table-column label="证据" min-width="220">
              <template #default="{ row }">
                <a v-for="item in row.artifacts" :key="item.id" :href="item.download_url" style="margin-right: 10px">
                  {{ item.artifact_type === "TRACE" ? "操作回放" : item.artifact_type === "SCREENSHOT" ? "失败截图" : item.artifact_type }}
                </a>
                <span v-if="!row.artifacts.length" class="muted">无失败证据</span>
              </template>
            </el-table-column>
            <el-table-column label="操作" width="90">
              <template #default="{ row }">
                <el-button link type="primary" @click="goRun(row.id)">打开</el-button>
              </template>
            </el-table-column>
          </el-table>
          <p v-else class="trace-empty">还没有 Web 执行记录。</p>
        </template>
      </div>
    </el-drawer>
  </div>
</template>

<script setup lang="ts">
import CoverageNext from "@/components/CoverageNext.vue";
import { readTrail, saveTrail, coverageAction, scopeTarget } from "@/utils/coverageWork";
import { saveApiSelection } from "@/utils/apiSelection";
import type { CoverageSource } from "@/api/reports";
import AssetOrigin from "@/components/AssetOrigin.vue";
import { useNarrowLayout } from "@/composables/useNarrowLayout";
import { formatDateTime } from "@/utils/datetime";
import "@/styles/asset-review.css";
import { ElMessage } from "element-plus";
import RefundReview from "@/components/RefundReview.vue";
import { coverageRate, firstRisk, reportProblem, reviewTarget } from "@/utils/coverageChecks";
import ChangeReview from "@/components/ChangeReview.vue";
import CandidateReview from "@/components/CandidateReview.vue";
import TestingDelivery from "@/components/TestingDelivery.vue";
import { computed, nextTick, onUnmounted, ref, watch } from "vue";
import type { Component } from "vue";
import { onBeforeRouteLeave, useRoute, useRouter } from "vue-router";
import {
  Aim,
  ArrowRight,
  CircleCheck,
  Collection,
  Document,
  InfoFilled,
  List,
  Promotion,
  Refresh,
  Search,
  Warning,
} from "@element-plus/icons-vue";
import ReviewChecklist from "@/components/ReviewChecklist.vue";
import { coverageChecklist } from "@/utils/reviewChecklist";
import QualityFlow from "@/components/QualityFlow.vue";
import ReviewReturn from "@/components/ReviewReturn.vue";
import { qualityBack } from "@/utils/qualityReview";
import { coverageOrder, coverageStates as STATE_ORDER, issueRequirement, loadFilters,
  qualityDetailProblem, savedFilters, validProjectQuery } from "@/utils/qualityFlow";
import { getQualityReport } from "@/api/quality";
import PageSizeChoice from "@/components/PageSizeChoice.vue";
import type { Project } from "@/api/projects";
import { getCoverage, getRequirementTrace, type CoverageItem, type CoverageResult, type TraceResult } from "@/api/reports";

type Tone = "warning" | "info" | "danger" | "success" | "neutral";

const STATE_META: Record<string, { label: string; tone: Tone }> = {
  no_testpoint: { label: "无测试点", tone: "warning" },
  no_case: { label: "无用例", tone: "warning" },
  pending_review: { label: "待审核", tone: "info" },
  not_executed: { label: "未执行", tone: "info" },
  failed: { label: "失败", tone: "danger" },
  partial: { label: "部分失败", tone: "warning" },
  insufficient: { label: "证据不足", tone: "warning" },
  needs_review: { label: "复跑待复核", tone: "warning" },
  passed: { label: "检查通过", tone: "success" },
};
const DESIGN_STAGE_ICONS: Record<string, Component> = {
  requirements: List,
  with_testpoint: Aim,
  with_case: Collection,
  with_approved_case: CircleCheck,
};

interface DesignStage {
  key: string;
  label: string;
  value: number;
}
const route = useRoute();
const router = useRouter();
const projects = ref<Project[]>([]);
// 项目列表验证完成前既不查全量，也不替换原链接。
const projectId = ref<number | null>(null);
const fromQuality = computed(()=>!!qualityBack(route.query) && String(projectId.value)===route.query.project_id);
const resumeNote = ref("");
const activeProject = computed(() => projects.value.find(p => p.id === projectId.value && p.status === "active"));
const changeReview = ref<InstanceType<typeof ChangeReview>>();
const testingDelivery = ref<InstanceType<typeof TestingDelivery>>();
const candidateReview = ref<InstanceType<typeof CandidateReview>>();
let loadSeq = 0;
const narrow = useNarrowLayout(900);
const module = ref("");
const moduleOptions = ref<string[]>([]);
const keyword = ref("");
const statusFilter = ref("all");
const loading = ref(false);
const loadError = ref("");
const data = ref<CoverageResult | null>(null);
const readAt = ref(new Date());
// 方案 66：全部项目范围可返回 3549 条需求，列表只渲染当前页，避免 Element Plus 表格一次挂载数千行。
const page = ref(1);
const pageSize = ref(20);
const detailRef = ref<HTMLElement | null>(null);
const traceVisible = ref(false);
const traceLoading = ref(false);
const traceError = ref(false);
const traceId = ref(0);
let traceSeq = 0;
const trace = ref<TraceResult | null>(null);
const trailKey = ref("");
const traceItem = computed(()=>items.value.find(row=>row.requirement.id===trace.value?.requirement.id));
const traceCaseNames = computed(() => new Map((trace.value?.cases ?? []).map(row => [row.id, row.name])));

const countFormatter = new Intl.NumberFormat("zh-CN");
function formatCount(value: number): string {
  return countFormatter.format(Math.max(0, Math.round(Number(value) || 0)));
}

const summary = computed(() => {
  const source: Record<string, number | string> = data.value?.summary ?? {};
  const read = (key: string): number => {
    const value = source[key];
    const num = typeof value === "number" ? value : Number(value);
    return Number.isFinite(num) ? num : 0;
  };
  return {
    requirements: read("requirements"),
    with_testpoint: read("with_testpoint"),
    with_case: read("with_case"),
    with_approved_case: read("with_approved_case"),
    unreviewed_points: read("unreviewed_points"),
    unreviewed_cases: read("unreviewed_cases"),
    with_scenario: read("with_scenario"),
    with_approved_scenario: read("with_approved_scenario"),
    executed: read("executed"),
    insufficient: read("insufficient"),
    needs_review: read("needs_review"),
    passed: read("passed"),
    failed: read("failed"),
    partial: read("partial"),
    not_executed: read("not_executed"),
    uncovered: read("uncovered"),
    api_cases: read("api_cases"),
    functional_cases: read("functional_cases"),
    testpoints: read("testpoints"),
    scenarios: read("scenarios"),
  };
});
const items = computed<CoverageItem[]>(() => data.value?.items ?? []);
const reviewRequirements = computed(() => items.value.map(row => row.requirement)
  .filter(r => activeProject.value && r.project_id === activeProject.value.id));
const traceEvidence = computed(() => traceItem.value?.evidence);
// A single failed chain can affect several checks. Link to its frozen run once.
const retryLinks = computed(() => {
  const seen = new Set<string>();
  return (traceEvidence.value?.retry_sources || []).filter(source => {
    const key = source.kind + source.run_id;
    if (seen.has(key)) return false;
    seen.add(key);
    return true;
  });
});
const currentModule = computed(() => (module.value || "").trim());
const staleCount = computed(() => items.value.filter((item) => item.requirement.stale).length);
function onProjectsReady(list: Project[]) {
  projects.value = list;
}
const scopeLabel = computed(() => {
  let projectLabel = "全部项目";
  if (projectId.value === -1) projectLabel = "未归属项目";
  else if (projectId.value && projectId.value !== 0) {
    projectLabel = projects.value.find((item) => item.id === projectId.value)?.name || `项目 #${projectId.value}`;
  }
  return `${projectLabel} · ${currentModule.value || "全部模块"}`;
});
function projectRoute(path: string, extra: Record<string, string> = {}): string {
  const query = new URLSearchParams({ project_id: String(projectId.value ?? 0), ...extra });
  return `${path}?${query.toString()}`;
}
function goPath(path: string) {
  router.push(path);
}

function stateMeta(state: string) {
  return STATE_META[state] ?? { label: state || "未知", tone: "neutral" as Tone };
}
function stateLabel(state: string) {
  return stateMeta(state).label;
}
function stateTone(state: string) {
  return stateMeta(state).tone;
}
function reviewLabel(status: string) {
  const map: Record<string, string> = { approved: "已通过", draft: "草稿", needs_review: "待复核", rejected: "已驳回" };
  return map[status] || status || "-";
}
function execLabel(status: string) {
  const map: Record<string, string> = {
    incomplete: "不完整",
    unknown: "无场景结果",
    passed: "通过",
    failed: "失败",
    error: "异常",
    completed: "完成",
    cancelled: "已取消",
    skipped: "跳过",
    interrupted: "中断",
  };
  return map[status] || status || "-";
}
function priorityClass(priority: string) {
  return `priority-pill-${String(priority || "unknown").toLowerCase()}`;
}
function countStates(list: CoverageItem[]): Map<string, number> {
  const counts = new Map<string, number>();
  for (const item of list) counts.set(item.coverage_state, (counts.get(item.coverage_state) ?? 0) + 1);
  return counts;
}
const stateSummary = computed(() => {
  const counts = countStates(items.value);
  const keys = [...STATE_ORDER, ...Array.from(counts.keys()).filter((key) => !STATE_ORDER.includes(key))];
  return keys
    .map((key) => {
      const info = stateMeta(key);
      return { key, label: info.label, tone: info.tone, count: counts.get(key) ?? 0 };
    })
    .filter((state) => state.count > 0);
});
const stateBarAria = computed(() =>
  `覆盖状态分布：${stateSummary.value.map((state) => `${state.label} ${formatCount(state.count)} 条`).join("，")}`
);

const designStages = computed<DesignStage[]>(() => {
  const s = summary.value;
  return [
    { key: "requirements", label: "需求", value: s.requirements },
    { key: "with_testpoint", label: "有测试点", value: s.with_testpoint },
    { key: "with_case", label: "有用例", value: s.with_case },
    { key: "with_approved_case", label: "有已审用例", value: s.with_approved_case },
  ];
});
const mainGap = computed(() => {
  const stages = designStages.value;
  for (let index = 1; index < stages.length; index += 1) {
    if (stages[index].value < stages[index - 1].value) {
      return { from: stages[index - 1], to: stages[index], drop: stages[index - 1].value - stages[index].value };
    }
  }
  return null;
});
const everyRequirementCovered = computed(() => summary.value.requirements > 0 && summary.value.with_approved_case === summary.value.requirements);
const hasReviewWork = computed(() => summary.value.unreviewed_points + summary.value.unreviewed_cases > 0);
const reviewLink = computed(() => {
  for (const item of items.value) {
    const target = reviewTarget(item);
    if (target) return {
      label: `需求 ${item.requirement.id} · ${target.label}`,
      to: projectRoute(target.path, target.query),
    };
  }
});
const risk = computed(() => firstRisk(summary.value));
const conclusionTitle = computed(() => {
  const s = summary.value;
  if (s.failed + s.partial) return formatCount(s.failed + s.partial) + " 条需求存在失败，优先排查";
  if (risk.value) return formatCount(s.needs_review + s.insufficient) + " 条需求需要复核或补证";
  if (mainGap.value) return `${mainGap.value.to.label}仅 ${formatCount(mainGap.value.to.value)} / ${formatCount(mainGap.value.from.value)}`;
  if (s.not_executed && s.not_executed===s.requirements) return formatCount(s.not_executed) + " 条需求尚未执行";
  if (s.passed >= s.requirements && !hasReviewWork.value) return `全部 ${formatCount(s.requirements)} 条需求的当前检查通过`;
  return `${formatCount(s.with_approved_case)} / ${formatCount(s.requirements)} 条需求至少有一条已审用例`;
});
const conclusionDesc = computed(() => {
  const s = summary.value;
  if (mainGap.value) {
    return `共 ${formatCount(s.requirements)} 条需求，${formatCount(s.uncovered)} 条没有用例，${formatCount(s.executed)} 条有执行记录，${formatCount(s.passed)} 条检查通过。`;
  }
  if (everyRequirementCovered.value) {
    return `有执行记录的需求 ${formatCount(s.executed)} 条，当前检查通过 ${formatCount(s.passed)} 条，未执行 ${formatCount(s.not_executed)} 条。`;
  }
  return `当前范围共 ${formatCount(s.requirements)} 条需求。`;
});

// 和明细共用顺序与单条交接，避免把用户送回未筛选的全项目列表。
const nextStep = computed(() => {
  const row=orderedItems.value.find(item=>item.coverage_state!=="passed");
  if (!row) return null;
  const r=row.requirement;
  const requireReview=canWork(row) && !r.stale && ["draft","generated","needs_review"].includes(r.review_status);
  const checkSource=!canWork(row) || r.stale || r.review_status==="rejected";
  const label=checkSource ? "核对来源 "+r.id : requireReview ? "核对需求 "+r.id
    : risk.value ? "排查需求 "+r.id : "需求 "+r.id+" · "+coverageAction(row);
  const advice:Record<string,string>={
    failed:"先看", partial:"核对仍失败的检查", needs_review:"对照复跑和原记录",
    insufficient:"核对缺失证据", not_executed:"先确认可用的用例或场景",
    no_testpoint:"先补测试点", no_case:"先确认测试点再补用例", pending_review:"先复核未通过的设计",
  };
  const lead=checkSource ? "先核对原项目和版本" : requireReview ? "先核对需求原文"
    : advice[row.coverage_state] || "先看";
  return {row,label,text:lead+"「"+(r.title || "需求 "+r.id)+"」"};
});

const unassignedGap = computed(() => items.value.filter(item =>
  !(item.requirement.module_name || "").trim() && item.counts.cases === 0).length);
const moduleGaps = computed(() => {
  const groups = new Map<string, { name: string; total: number; uncovered: number }>();
  for (const item of items.value) {
    const name = (item.requirement.module_name || "").trim();
    if (!name) continue;
    const entry = groups.get(name) ?? { name, total: 0, uncovered: 0 };
    entry.total += 1;
    if (item.counts.cases === 0) entry.uncovered += 1;
    groups.set(name, entry);
  }
  return [...groups.values()].filter(group => group.uncovered > 0).sort((left, right) => {
    if (right.uncovered !== left.uncovered) return right.uncovered - left.uncovered;
    if (right.total !== left.total) return right.total - left.total;
    return left.name.localeCompare(right.name, "zh-CN");
  });
});
const moduleGapTop = computed(() => moduleGaps.value.slice(0, 8));
const moduleGapMore = computed(() => Math.max(0, moduleGaps.value.length - moduleGapTop.value.length));
const moduleGapMax = computed(() => Math.max(1, ...moduleGaps.value.map((item) => item.uncovered)));

const keywordBase = computed(() => {
  const kw = keyword.value.trim().toLowerCase();
  if (!kw) return items.value;
  if (/^#?[0-9]+$/.test(kw)) {
    const byId = items.value.filter(item => item.requirement.id === Number(kw.replace(/^#/,"")));
    if (byId.length || kw.startsWith("#")) return byId;
  }
  return items.value.filter((item) => item.requirement.title.toLowerCase().includes(kw));
});
const detailTabs = computed(() => {
  const counts = countStates(keywordBase.value);
  const keys = [...STATE_ORDER, ...Array.from(counts.keys()).filter((key) => !STATE_ORDER.includes(key))];
  const tabs: { key: string; label: string; tone: Tone; count: number }[] = [
    { key: "all", label: "全部", tone: "neutral", count: keywordBase.value.length },
  ];
  for (const key of keys) {
    const count = counts.get(key) ?? 0;
    if (count > 0 || statusFilter.value === key) {
      const info = stateMeta(key);
      tabs.push({ key, label: info.label, tone: info.tone, count });
    }
  }
  return tabs;
});
const filteredItems = computed(() => {
  const base = keywordBase.value;
  const list = statusFilter.value === "all" ? base : base.filter((item) => item.coverage_state === statusFilter.value);
  return hasDetailFilter.value ? [...list].sort(coverageOrder) : orderedItems.value;
});
const orderedItems=computed(()=>[...items.value].sort(coverageOrder));
function prepareChecklist(named:boolean) {
  return coverageChecklist({
    rows:filteredItems.value,project:projectId.value!,total:items.value.length,time:readAt.value,
    status:statusFilter.value==="all" ? "全部状态" : stateLabel(statusFilter.value),
    byModule:!!currentModule.value,keyword:!!keyword.value.trim(),label:row=>stateLabel(row.coverage_state),
  },named);
}
const pagedItems = computed(() => {
  const start = (page.value - 1) * pageSize.value;
  return filteredItems.value.slice(start, start + pageSize.value);
});
const hasDetailFilter = computed(() => keyword.value.trim() !== "" || statusFilter.value !== "all");
const detailCountText = computed(() =>
  hasDetailFilter.value ? `匹配 ${formatCount(filteredItems.value.length)} 条 / 当前范围 ${formatCount(items.value.length)} 条` : `共 ${formatCount(items.value.length)} 条`
);
const detailEmptyText = computed(() => (hasDetailFilter.value ? "当前明细筛选没有匹配的需求，试试清除筛选" : "当前范围还没有需求"));

function setStatusFilter(value: string) {
  statusFilter.value = value;
}
function clearDetailFilters() {
  statusFilter.value = "all";
  keyword.value = "";
}
function selectStateFromPanel(value: string) {
  keyword.value = "";
  page.value = 1;
  statusFilter.value = value;
  nextTick(() => detailRef.value?.scrollIntoView({ behavior: "smooth", block: "start" }));
}
function selectModule(name: string) {
  if (module.value === name) return;
  module.value = name;
}
function startDetailPage() {
  nextTick(()=>{
    detailRef.value?.focus({preventScroll:true});
    detailRef.value?.scrollIntoView({block:"start"});
  });
}
function changeDetailPage(selected:number) {
  if (page.value===selected) return;
  page.value=selected;
  startDetailPage();
}
function onSizeChange(size:number) {
  const first=(page.value-1)*pageSize.value;
  pageSize.value = size;
  page.value = Math.floor(first/size)+1;
  startDetailPage();
}

async function load() {
  if (projectId.value===null) return;
  const requestedPage=page.value;
  // 请求序号守卫：切换项目/深链时若旧的全量请求后返回，不得覆盖新项目数据（见 Web 自动化验证发现的竞态）。
  const seq = ++loadSeq;
  traceSeq++;
  if (trailKey.value) clearTrail();
  traceId.value=0;
  traceVisible.value = false;
  trace.value = null;
  data.value = null;
  page.value = 1;
  loading.value = true;
  loadError.value = "";
  try {
    const result = await getCoverage({
      project_id: projectId.value ?? 0,
      module: currentModule.value || undefined,
    });
    if (seq !== loadSeq) return;
    const problem = reportProblem(result, projectId.value ?? 0, currentModule.value);
    if (problem) {
      loadError.value = problem;
      return;
    }
    readAt.value = new Date();
    data.value = result;
    page.value = Math.max(1,Math.min(requestedPage,Math.ceil(filteredItems.value.length/pageSize.value)));
    if (!currentModule.value) {
      moduleOptions.value = Array.from(
        new Set(result.items.map((item) => (item.requirement.module_name || "").trim()).filter(Boolean))
      ).sort((left, right) => left.localeCompare(right, "zh-CN"));
    }
  } catch (error: any) {
    if (seq !== loadSeq) return;
    loadError.value = error?.message || "网络错误";
    data.value = null;
  } finally {
    if (seq === loadSeq) loading.value = false;
  }
}

async function openTrace(requirementId: number) {
  const seq = ++traceSeq;
  traceError.value = false;
  traceId.value = requirementId;
  trace.value = null;
  traceVisible.value = true;
  traceLoading.value = true;
  try {
    const result = await getRequirementTrace(requirementId);
    if (seq !== traceSeq) return;
    const expected = items.value.find(row => row.requirement.id === requirementId)?.requirement;
    if (!expected || result?.requirement?.id !== expected.id || result.requirement.project_id !== expected.project_id) {
      traceVisible.value = false;
      ElMessage.error("需求归属或编号已变化，请刷新报告后重新追溯。");
      return;
    }
    if ((result.requirement.document_id ?? null)!==(expected.document_id ?? null)) throw new Error();
    trace.value = result;
    const selected=traceItem.value;
    if (selected) rememberTrace(selected);
  } catch {
    if (seq === traceSeq) traceError.value = true;
  } finally {
    if (seq === traceSeq) traceLoading.value = false;
  }
}

const gaps=computed(()=>filteredItems.value.filter(row=>row.coverage_state!=="passed"));
const startGap=computed(()=>pagedItems.value.find(row=>row.coverage_state!=="passed") ?? gaps.value[0]);
const neighbors=computed(()=>{
  const id=trace.value?.requirement.id;
  const index=gaps.value.findIndex(row=>row.requirement.id===id);
  const outside=!filteredItems.value.some(row=>row.requirement.id===id);
  const start=Math.min(gaps.value.length-1,(page.value-1)*pageSize.value);
  return {
    position:index+1,outside,
    previous:index>0 ? gaps.value[index-1].requirement.id : 0,
    next:gaps.value[index<0?Math.max(start,0):index+1]?.requirement.id ?? 0,
  };
});
function returned({row}:{row:CoverageItem}) { return row.requirement.id===traceId.value?"returned":""; }
function canWork(row:CoverageItem) {
  return projects.value.some(p=>p.id===row.requirement.project_id && p.status==="active");
}
function moveTo(id:number) {
  const index=filteredItems.value.findIndex(row=>row.requirement.id===id);
  if (index<0) return;
  page.value=Math.floor(index/pageSize.value)+1;
  void openTrace(id);
}
function clearTrail() {
  trailKey.value="";
  if (route.path!=="/reports" || (route.query.coverage_ref===undefined && route.query.focus_requirement===undefined)) return;
  const query={...route.query};
  delete query.coverage_ref;
  delete query.focus_requirement;
  void router.replace({query});
}
async function rememberTrace(row:CoverageItem) {
  const r=row.requirement;
  try {
    trailKey.value=saveTrail(sessionStorage,{
      project:projectId.value ?? 0,owner:r.project_id ?? -1,requirement:r.id,document:r.document_id ?? null,
      module:currentModule.value,keyword:keyword.value,status:statusFilter.value,page:page.value,size:pageSize.value,
    },trailKey.value);
    if (route.path==="/reports" && route.query.coverage_ref!==trailKey.value) {
      // 初始定位只消费一次。连续核对后刷新须回到当前条目。
      const query={...route.query};
      query.coverage_ref=trailKey.value;
      delete query.focus_requirement;
      await router.replace({query});
    }
  } catch {
    clearTrail();
    ElMessage.warning("标签页暂时无法保留筛选，可用浏览器返回并核对原需求编号。");
  }
}
function continueWork(target:{path:string;query:Record<string,string>}) {
  void router.push({path:target.path,query:{...target.query,coverage_ref:trailKey.value || undefined}});
}
function selectApi(ids:number[]) {
  const row=traceItem.value;
  if (!row || !trace.value || !canWork(row) || !row.requirement.project_id) return;
  const eligible=trace.value.cases.filter(c=>c.case_type==="api" && c.status==="approved" && !c.stale);
  if (!ids.length || ids.length!==eligible.length || ids.some((id,i)=>id!==eligible[i].id)) {
    ElMessage.warning("选例已变化，请刷新后重新核对");
    return;
  }
  try {
    const pid=row.requirement.project_id;
    const selection_ref=saveApiSelection(pid,ids);
    continueWork({path:"/executions",query:{project_id:String(pid),selection_ref}});
  } catch (e) { ElMessage.error(e instanceof Error ? e.message : "未能交接选例"); }
}
function goExecution(id:number,result?:number,cid?:number|null,row=traceItem.value) {
  if (!row || !Number.isSafeInteger(id) || id<1) return;
  const query:Record<string,string>={id:String(id),project_id:String(row.requirement.project_id ?? -1)};
  if (result!==undefined) {
    query.result_id=String(result);
    if (cid!==undefined && cid!==null) query.result_case=String(cid);
  }
  continueWork({path:"/executions",query});
}
function goRun(id:number,scenarioId?:number,row=traceItem.value) {
  if (!row || !Number.isSafeInteger(id) || id<1) return;
  const query:Record<string,string>={id:String(id),project_id:String(row.requirement.project_id ?? -1)};
  if (scenarioId) query.scenario_id=String(scenarioId);
  continueWork({path:"/e2e/runs",query});
}
function openSource(source:CoverageSource,row=traceItem.value) {
  if (source.kind==="api") goExecution(source.run_id,source.result_id,source.asset_id,row);
  else goRun(source.run_id,source.asset_id,row);
}
async function startWork(row:CoverageItem) {
  const r=row.requirement;
  if (!canWork(row)) { await openTrace(r.id); return; }
  const target=(r.stale || r.review_status!=="approved") && scopeTarget(row,"requirement",r.id);
  if (target) target.query.review_status="all";
  const sources=row.evidence?.failure_sources?.length ? row.evidence.failure_sources : row.evidence?.retry_sources;
  if (!target && sources?.length!==1) { await openTrace(r.id); return; }
  const seq=++traceSeq;
  traceId.value=r.id;
  await rememberTrace(row);
  if (seq!==traceSeq || route.path!=="/reports" || !items.value.includes(row)) return;
  if (target) continueWork(target);
  else if (sources?.[0]) openSource(sources[0],row);
}
watch(traceVisible,visible=>{
  if (visible) return;
  ++traceSeq;
  clearTrail();
  const id=traceId.value;
  if (id) nextTick(()=>detailRef.value?.querySelector<HTMLElement>('[data-req="'+id+'"]')?.scrollIntoView({block:"center"}));
});

function filters() {
  return {module:currentModule.value,keyword:keyword.value,status:statusFilter.value,page:page.value,size:pageSize.value};
}
onBeforeRouteLeave((to,from)=>{
  if (to.path!=="/quality" || projectId.value===null || !data.value) return;
  try {
    const history=router.options.history;
    // 浏览器后退时已指向目标记录，不能改写目标。历史里只留随机标识，筛选值仅存当前标签页。
    const entry=history.state.current===from.fullPath ? crypto.randomUUID() : undefined;
    savedFilters(sessionStorage,projectId.value,filters(),entry);
    if (entry) history.replace(from.fullPath,{coverageEntry:entry});
  } catch { ElMessage.info("当前标签页无法保留明细筛选。"); }
});
let restoring=false;
watch([keyword,statusFilter],()=>{ if (!restoring) page.value=1; },{flush:"sync"});
watch(module,()=>{
  if (restoring || projectId.value===null) return;
  resumeNote.value="";
  clearDetailFilters();
  page.value=1;
  void load();
},{flush:"sync"});

watch(projectId,async (project,previous)=>{
  ++loadSeq;
  ++traceSeq;
  traceVisible.value=false;
  data.value=null;
  loadError.value=resumeNote.value="";
  loading.value=false;
  traceId.value=0;
  trailKey.value="";
  const query=route.query;
  const initial=previous===null && query.project_id===String(project);
  const token=initial && typeof query.coverage_ref==="string" ? query.coverage_ref : "";
  let trail=null, saved=null;
  try {
    if (token) trail=readTrail(sessionStorage,token);
    else if (initial && query.focus_requirement===undefined) {
      const entry=router.options.history.state.coverageEntry;
      if (entry!==undefined || query.resume==="1") saved=loadFilters(sessionStorage,project!,entry);
    }
  } catch { /* 存储被禁用时仍可浏览。 */ }
  if (trail?.project!==project) trail=null;
  const start=trail ?? saved;
  restoring=true;
  module.value=start?.module ?? "";
  moduleOptions.value=module.value ? [module.value] : [];
  keyword.value=start?.keyword ?? "";
  statusFilter.value=start?.status ?? "all";
  pageSize.value=start?.size ?? 20;
  page.value=start?.page ?? 1;
  restoring=false;
  if (project===null) return;
  const sequence=loadSeq+1;
  await load();
  if (loadSeq!==sequence || !data.value || route.path!=="/reports") return;
  if (start?.module) void restoreModules(project,sequence);
  if (saved && (saved.module || saved.keyword || saved.status!=="all" || saved.page>1)) {
    resumeNote.value="已恢复本标签页的覆盖筛选，明细已按当前数据更新。";
    await nextTick();
    detailRef.value?.scrollIntoView({block:"start"});
  }
  if (initial && query.focus_requirement!==undefined) {
    const raw=query.focus_requirement;
    const item=items.value.find(row=>row.requirement.project_id===project && String(row.requirement.id)===raw);
    const back=qualityBack(query);
    let verified=false;
    if (back && item && project && validProjectQuery(query.project_id,false)) {
      // 深链必须能从原报告的该条问题反查到同一需求，仅同名或同项目还不够。
      const previousTrace=traceSeq;
      try {
        const report=await getQualityReport(Number(back.query.report_id));
        if (!qualityDetailProblem(report) && report.id===Number(back.query.report_id) &&
            (report.project_id ?? 0)===Number(back.query.report_project)) {
          const issue=report.issues[Number(back.query.finding)-1];
          const ref=issue && issueRequirement(issue,report.project_id);
          verified=ref?.id===item.requirement.id && ref.project===project;
        }
      } catch { /* 核对失败留在列表，不打开其他需求。 */ }
      if (loadSeq!==sequence || traceSeq!==previousTrace || route.path!=="/reports") return;
    }
    if (!verified || !item) {
      resumeNote.value="原质量问题关联的需求已不在本项目或链接已失效，请返回原报告核对。";
      return;
    }
    moveTo(item.requirement.id);
    return;
  }
  if (!initial || query.coverage_ref===undefined) return;
  if (!trail) {
    resumeNote.value="上次的定位已失效，请重新选择需求。";
    clearTrail();
    return;
  }
  const row=items.value.find(item=>item.requirement.id===trail.requirement);
  if (!row || (row.requirement.project_id ?? -1)!==trail.owner || (row.requirement.document_id ?? null)!==trail.document) {
    resumeNote.value="原需求已移出该范围，保留原筛选供核对。";
    clearTrail();
    return;
  }
  const index=filteredItems.value.indexOf(row);
  if (index>=0) page.value=Math.floor(index/pageSize.value)+1;
  trailKey.value=token;
  void openTrace(row.requirement.id);
},{flush:"sync"});

async function restoreModules(project:number,sequence:number) {
  try {
    const all=await getCoverage({project_id:project});
    if (sequence===loadSeq && !reportProblem(all,project,"")) moduleOptions.value=
      [...new Set(all.items.map(i=>i.requirement.module_name?.trim()).filter(Boolean))].sort((a,b)=>a.localeCompare(b,"zh-CN"));
  } catch { /* 可清除模块后再重新选择。 */ }
}
onUnmounted(()=>{ ++loadSeq; ++traceSeq; });
</script>

<style scoped>
.returned,:deep(.returned > td.el-table__cell) { background:var(--el-color-primary-light-9); }
.coverage-table .status-cell .el-button { margin:0; align-self:flex-start; }
.module-select { width:180px; }
.analysis { border-top:1px solid var(--app-border-light); margin-top:12px; }
.analysis summary { padding-top:10px; cursor:pointer; color:var(--app-brand); font-weight:550; font-size:13px; line-height:1.65; }
.analysis summary span { font-weight:400; color:var(--app-text-secondary); margin-left:16px; }
.analysis .report-panels { margin:14px 0 0; }
.continue-actions :deep(.el-button) { margin:0; }
.continue-actions { margin-left:auto; display:flex; flex-wrap:wrap; gap:6px; }
.check-related { color:var(--app-brand); margin-right:12px; }
.resume-note { margin:0 0 12px; font-size:13px; color:var(--app-warning-text); }
.overview-card,
.panel,
.detail-card {
  background: var(--app-card-bg);
  border: 1px solid var(--app-border);
  border-radius: var(--radius-md);
}
.overview-card {
  padding: 16px 18px;
  margin-bottom: 14px;
}
.overview-top {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 16px;
}
.overview-copy {
  min-width: 0;
}
.eyebrow {
  color: var(--app-text-secondary);
  font-size: 12px;
}
.conclusion-line {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px 10px;
  margin-top: 4px;
}
.conclusion-title {
  margin: 0;
  color: var(--app-text-primary);
  font-size: 21px;
  font-weight: 650;
  line-height: 1.35;
  font-variant-numeric: tabular-nums;
}
.gap-pill {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 2px 8px;
  border: 1px solid var(--app-warning-border);
  border-radius: 999px;
  background: var(--app-warning-surface);
  color: var(--app-warning-text);
  font-size: 11.5px;
  line-height: 1.5;
}
.gap-pill.gap-ok {
  border-color: var(--app-success-border);
  background: var(--app-success-surface);
  color: var(--app-success-text);
}
.conclusion-desc {
  margin: 6px 0 0;
  color: var(--app-text-secondary);
  font-size: 12.5px;
  line-height: 1.6;
}
.overview-total {
  display: flex;
  flex-direction: column;
  align-items: flex-end;
  flex: none;
  min-width: 110px;
  padding-left: 18px;
  border-left: 1px solid var(--app-border-light);
}
.total-label {
  color: var(--app-text-secondary);
  font-size: 12px;
}
.total-number {
  margin-top: 2px;
  color: var(--app-brand);
  font-size: 26px;
  line-height: 1.1;
  font-weight: 700;
  font-variant-numeric: tabular-nums;
}
.total-note {
  margin-top: 3px;
  color: var(--app-text-hint);
  font-size: 11.5px;
}

.flow-head {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 6px 10px;
  margin-top: 16px;
}
.flow-title {
  color: var(--app-text-primary);
  font-size: 13px;
  font-weight: 600;
}
.flow-hint {
  color: var(--app-text-hint);
  font-size: 11.5px;
}
.coverage-flow {
  display: flex;
  align-items: stretch;
  gap: 8px;
  margin-top: 8px;
}
.stage-node {
  display: flex;
  align-items: center;
  gap: 10px;
  flex: 1;
  min-width: 0;
  padding: 10px 12px;
  border: 1px solid var(--app-border-light);
  border-radius: var(--radius-md);
  background: var(--app-fill);
}
.stage-node.is-gap {
  background: var(--app-warning-surface);
  border-color: var(--app-warning-border);
}
.stage-icon {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex: none;
  width: 34px;
  height: 34px;
  border-radius: var(--radius-sm);
  background: var(--app-info-surface);
  color: var(--app-brand);
  font-size: 18px;
}
.stage-node.is-gap .stage-icon {
  background: var(--app-card-bg);
  color: var(--app-warning-text);
}
.stage-main {
  min-width: 0;
}
.stage-label {
  overflow: hidden;
  color: var(--app-text-secondary);
  font-size: 12px;
  line-height: 1.4;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.stage-value {
  margin-top: 1px;
  color: var(--app-text-primary);
  font-size: 21px;
  font-weight: 650;
  line-height: 1.2;
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}
.stage-rate {
  margin-left: 4px;
  color: var(--app-text-hint);
  font-size: 11px;
  font-weight: 400;
}
.flow-arrow {
  flex: none;
  align-self: center;
  color: var(--app-text-hint);
  font-size: 14px;
}
.asset-totals {
  margin-top: 10px;
  padding-top: 8px;
  border-top: 1px dashed var(--app-border-light);
  color: var(--app-text-secondary);
  font-size: 11.5px;
  line-height: 1.6;
}
.design-open {
  display:flex; flex-wrap:wrap; gap:4px 12px; align-items:baseline;
  margin-top:8px; font-size:13px; line-height:1.6;
}
.design-open strong, .chain-cell .open-count { color:var(--app-warning-text); }
.design-open a { color:var(--el-color-primary); text-underline-offset:3px; }
.execution-facts {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 6px 16px;
  margin-top: 8px;
  padding-top: 9px;
  border-top: 1px solid var(--app-border-light);
  color: var(--app-text-secondary);
  font-size: 12px;
}
.execution-label {
  color: var(--app-text-primary);
  font-weight: 600;
}
.exec-item {
  white-space: nowrap;
}
.exec-item b {
  color: var(--app-text-primary);
  font-size: 13.5px;
  font-weight: 600;
  font-variant-numeric: tabular-nums;
}
.exec-item small {
  margin-left: 3px;
  color: var(--app-text-hint);
  font-size: 11px;
}
.exec-item.is-success b {
  color: var(--app-success-text);
}
.exec-item.is-danger b {
  color: var(--app-danger-text);
}
.next-step {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px 14px;
  margin-top: 12px;
  padding: 9px 12px;
  border: 1px solid var(--app-info-border);
  border-radius: var(--radius-md);
  background: var(--app-info-surface);
}
.next-copy {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 4px 10px;
  min-width: 0;
}
.next-eyebrow {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  flex: none;
  color: var(--app-brand);
  font-size: 12px;
  font-weight: 600;
}
.next-text {
  color: var(--app-text-primary);
  font-size: 12.5px;
  line-height: 1.5;
}
.next-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  max-width: 100%;
}
.next-actions :deep(.el-button) { margin-left: 0; }
.next-text { overflow-wrap:anywhere; display:-webkit-box; -webkit-line-clamp:2; -webkit-box-orient:vertical; overflow:hidden; }
.next-copy { flex:1 1 280px; }
.next-text { flex:1 1 180px; }

.report-panels {
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(0, 1.15fr);
  gap: 14px;
  margin-bottom: 14px;
}
.panel {
  padding: 14px 16px;
  min-width: 0;
}
.panel-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 10px;
  margin-bottom: 10px;
}
.panel-title-row {
  display: flex;
  align-items: center;
  gap: 4px;
}
.panel-head h3 {
  margin: 0;
  color: var(--app-text-primary);
  font-size: 14px;
  font-weight: 600;
}
.panel-info {
  color: var(--app-text-hint);
  cursor: help;
  font-size: 14px;
}
.panel-sub {
  display: block;
  margin-top: 2px;
  color: var(--app-text-secondary);
  font-size: 11.5px;
  line-height: 1.4;
}
.panel-hint {
  flex: none;
  color: var(--app-text-hint);
  font-size: 11.5px;
  white-space: nowrap;
}
.state-bar {
  display: flex;
  gap: 2px;
  height: 10px;
  margin-top: 4px;
  overflow: hidden;
  border-radius: 999px;
  background: var(--app-fill);
}
.state-bar-seg {
  flex: 0 1 0;
  min-width: 6px;
  border-radius: 999px;
  background: var(--tone-solid);
}
.state-legend {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 3px 10px;
  margin-top: 9px;
}
.state-legend-item {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
  padding: 4px 6px;
  border: 0;
  border-radius: var(--radius-sm);
  background: transparent;
  color: var(--app-text-primary);
  cursor: pointer;
  font: inherit;
  text-align: left;
}
.state-legend-item:hover {
  background: var(--app-hover-bg);
}
.state-legend-item.active {
  background: var(--app-info-surface);
}
.state-dot {
  display: inline-block;
  flex: none;
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: var(--tone-solid);
}
.state-name {
  overflow: hidden;
  color: var(--app-text-secondary);
  font-size: 12px;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.state-count {
  margin-left: auto;
  color: var(--app-text-primary);
  font-size: 12px;
  font-weight: 600;
  font-variant-numeric: tabular-nums;
}
.panel-note {
  margin: 9px 0 0;
  color: var(--app-text-secondary);
  font-size: 11.5px;
  line-height: 1.5;
}
.panel-note strong {
  color: var(--app-text-primary);
  font-variant-numeric: tabular-nums;
}
.module-gaps {
  display: flex;
  flex-direction: column;
  gap: 1px;
}
.module-gap {
  display: grid;
  grid-template-columns: minmax(90px, 1.05fr) minmax(70px, 1.6fr) 42px;
  align-items: center;
  gap: 10px;
  width: 100%;
  padding: 5px 6px;
  border: 0;
  border-radius: var(--radius-sm);
  background: transparent;
  color: var(--app-text-primary);
  cursor: pointer;
  font: inherit;
  text-align: left;
}
.module-gap:hover {
  background: var(--app-hover-bg);
}
.module-gap.active {
  background: var(--app-info-surface);
}
.module-name {
  overflow: hidden;
  color: var(--app-text-secondary);
  font-size: 12px;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.module-bar {
  display: block;
  height: 6px;
  overflow: hidden;
  border-radius: 999px;
  background: var(--app-fill);
}
.module-bar > span {
  display: block;
  height: 100%;
  min-width: 2px;
  border-radius: 999px;
  background: var(--app-warning);
}
.module-count {
  color: var(--app-text-secondary);
  font-size: 12px;
  font-weight: 600;
  text-align: right;
  font-variant-numeric: tabular-nums;
}
.module-foot,
.panel-empty {
  margin: 8px 0 0;
  color: var(--app-text-hint);
  font-size: 11.5px;
}

.detail-card {
  padding: 14px 16px 10px;
}
.detail-head {
  margin-bottom: 10px;
}
.detail-title-row {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 6px 10px;
}
.detail-title-row h3 {
  margin: 0;
  color: var(--app-text-primary);
  font-size: 15px;
  font-weight: 600;
}
.detail-card { scroll-margin-top:12px; }
.detail-count {
  color: var(--app-text-secondary);
  font-size: 12px;
}
.detail-filter-note {
  color: var(--app-text-hint);
  font-size: 11.5px;
}
.detail-filters {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px 12px;
  margin-top: 9px;
}
.status-tabs {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}
.status-tab {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 3px 9px;
  border: 1px solid var(--app-border);
  border-radius: 999px;
  background: var(--app-card-bg);
  color: var(--app-text-secondary);
  cursor: pointer;
  font: inherit;
  font-size: 12px;
  line-height: 1.5;
}
.status-tab:hover {
  background: var(--app-hover-bg);
}
.status-tab.active {
  border-color: var(--app-info-border);
  background: var(--app-info-surface);
  color: var(--app-brand);
  font-weight: 600;
}
.tab-count {
  color: var(--app-text-hint);
  font-size: 11px;
  font-variant-numeric: tabular-nums;
}
.status-tab.active .tab-count {
  color: var(--app-brand);
}
.keyword-input {
  width: 220px;
  max-width: 100%;
}

.coverage-table {
  width: 100%;
}
.coverage-table :deep(.el-table__header th) {
  background: var(--app-fill);
  color: var(--app-text-secondary);
  font-size: 12px;
  font-weight: 600;
}
.coverage-table :deep(.el-table__row td) {
  padding: 9px 0;
  vertical-align: middle;
}
.req-cell {
  min-width: 0;
}
.req-title {
  display: block;
  overflow: hidden;
  color: var(--app-text-primary);
  font-size: 13.5px;
  font-weight: 550;
  line-height: 1.45;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.req-meta {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 3px 6px;
  margin-top: 4px;
  color: var(--app-text-secondary);
  font-size: 11.5px;
  line-height: 1.45;
}
.meta-sep {
  color: var(--app-text-muted);
}
.priority-pill {
  display: inline-flex;
  align-items: center;
  padding: 0 4px;
  border: 1px solid var(--app-border);
  border-radius: 4px;
  font-size: 10.5px;
  font-weight: 600;
  line-height: 1.45;
}
.priority-pill-p0 {
  border-color: var(--app-danger-border);
  background: var(--app-danger-surface);
  color: var(--app-danger-text);
}
.priority-pill-p1 {
  border-color: var(--app-warning-border);
  background: var(--app-warning-surface);
  color: var(--app-warning-text);
}
.priority-pill-p2 {
  border-color: var(--app-info-border);
  background: var(--app-info-surface);
  color: var(--app-brand);
}
.priority-pill-p3,
.priority-pill-unknown {
  background: var(--app-fill);
  color: var(--app-text-secondary);
}
.stale-chip {
  display: inline-flex;
  align-items: center;
  padding: 0 4px;
  border: 1px solid var(--app-warning-border);
  border-radius: 4px;
  background: var(--app-warning-surface);
  color: var(--app-warning-text);
  font-size: 10.5px;
  line-height: 1.45;
}
.chain-cell {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 3px 9px;
  font-size: 12px;
  color: var(--app-text-secondary);
  line-height: 1.5;
}
.chain-item {
  white-space: nowrap;
}
.chain-item b {
  color: var(--app-text-primary);
  font-weight: 600;
  font-variant-numeric: tabular-nums;
}
.chain-item.zero b {
  color: var(--app-text-hint);
  font-weight: 400;
}
.status-cell {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 3px;
}
.coverage-chip {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 2px 7px;
  border: 1px solid var(--tone-border);
  border-radius: 999px;
  background: var(--tone-bg);
  color: var(--tone-fg);
  font-size: 11.5px;
  line-height: 1.45;
  white-space: nowrap;
}
.exec-line {
  color: var(--app-text-secondary);
  font-size: 11px;
  line-height: 1.4;
}

.table-footer {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px 12px;
  margin-top: 8px;
}
.sort-note {
  color: var(--app-text-hint);
  font-size: 11.5px;
}
.table-footer :deep(.el-pagination) {
  flex-wrap: wrap;
  justify-content: flex-end;
  row-gap: 6px;
}
.detail-empty {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 4px;
  padding: 16px 0 22px;
}

.empty-report,
.loading-card {
  margin-top: 4px;
  padding: 24px 20px;
  border: 1px solid var(--app-border);
  border-radius: var(--radius-md);
  background: var(--app-card-bg);
}
.empty-report {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 6px;
  padding: 32px 20px;
  text-align: center;
}
.empty-icon {
  color: var(--app-text-hint);
  font-size: 34px;
}
.empty-report h3 {
  margin: 2px 0 0;
  color: var(--app-text-primary);
  font-size: 16px;
  font-weight: 600;
}
.empty-report p {
  max-width: 560px;
  margin: 0;
  color: var(--app-text-secondary);
  font-size: 12.5px;
  line-height: 1.6;
}
.empty-steps {
  display: flex;
  flex-wrap: wrap;
  justify-content: center;
  gap: 4px 18px;
  margin: 2px 0 4px;
  padding: 0;
  color: var(--app-text-secondary);
  font-size: 12px;
  list-style: decimal;
}
.empty-steps li {
  list-style-position: inside;
}
.empty-actions {
  display: flex;
  flex-wrap: wrap;
  justify-content: center;
  gap: 8px;
  margin-top: 4px;
}
.empty-hint {
  color: var(--app-text-hint);
  font-size: 11.5px;
}

.evidence-detail {
  padding: 12px 16px;
  margin-bottom: 12px;
  border-radius: 8px;
  background: var(--el-fill-color-light);
  font-size: 13px;
  line-height: 1.8;
}
.evidence-detail strong { margin-right: 16px; }
.evidence-detail ul { max-height: 180px; overflow: auto; margin: 4px 0 0; padding-left: 18px; }
.trace-intro {
  margin: 0 0 10px;
  color: var(--app-text-secondary);
  font-size: 12.5px;
  line-height: 1.6;
}
.trace-empty {
  margin: 6px 0 12px;
  padding: 8px 10px;
  border-radius: var(--radius-sm);
  background: var(--app-fill);
  color: var(--app-text-secondary);
  font-size: 12px;
  line-height: 1.5;
}

/* 语义色：chip / dot / bar 共用一组变量；不写硬编码色值。 */
.tone-warning {
  --tone-bg: var(--app-warning-surface);
  --tone-border: var(--app-warning-border);
  --tone-fg: var(--app-warning-text);
  --tone-solid: var(--app-warning);
}
.tone-info {
  --tone-bg: var(--app-info-surface);
  --tone-border: var(--app-info-border);
  --tone-fg: var(--app-brand);
  --tone-solid: var(--app-brand);
}
.tone-danger {
  --tone-bg: var(--app-danger-surface);
  --tone-border: var(--app-danger-border);
  --tone-fg: var(--app-danger-text);
  --tone-solid: var(--app-danger);
}
.tone-success {
  --tone-bg: var(--app-success-surface);
  --tone-border: var(--app-success-border);
  --tone-fg: var(--app-success-text);
  --tone-solid: var(--app-success);
}
.tone-neutral {
  --tone-bg: var(--app-fill);
  --tone-border: var(--app-border);
  --tone-fg: var(--app-text-secondary);
  --tone-solid: var(--app-text-hint);
}

@media (max-width: 1100px) {
  .report-panels {
    grid-template-columns: 1fr;
  }
}
@media (max-width: 960px) {
  .overview-top {
    flex-wrap: wrap;
  }
  .overview-total {
    flex: 1 1 100%;
    flex-direction: row;
    align-items: baseline;
    gap: 8px;
    padding: 8px 0 0;
    border-top: 1px solid var(--app-border-light);
    border-left: 0;
  }
  .total-number {
    font-size: 22px;
  }
  .coverage-flow {
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 8px;
  }
  .flow-arrow {
    display: none;
  }
}
@media (max-width: 640px) {
  .stage-node { padding: 8px; gap: 6px; }
  .stage-icon { display: none; }
  .stage-label { white-space: normal; }
  .next-actions :deep(.el-button) { min-height: 32px; }
  .state-legend {
    grid-template-columns: 1fr;
  }
  .panel-hint {
    display: none;
  }
  .keyword-input {
    width: 100%;
  }
}
.retry-links { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; margin: 10px 0 8px; }
.retry-links .el-button { margin-left: 0; }
.compact-trace article, .compact-coverage article { padding: 12px 0; border-top: 1px solid var(--app-border); overflow-wrap: anywhere; }
.trace-top { display: flex; align-items: center; flex-wrap: wrap; gap: 6px 10px; }
.trace-top { color: var(--app-text-secondary); font-size: 13px; }
.trace-top strong { color: var(--app-text-primary); }
.trace-top .el-button { margin-left: auto; min-height: 32px; }
.compact-coverage .chain-cell { margin: 10px 0 4px; }
.compact-coverage .req-title { flex: 1; min-width: 0; white-space: normal; font-size: 15px; }
.report-trace :deep(.el-button.is-link) {
  max-width: 100%;
  height: auto;
  line-height: 1.5;
  white-space: normal;
  overflow-wrap: anywhere;
}
.compact-trace { max-height: 350px; overflow-y: auto; }
.compact-trace a { display: inline-block; margin-right: 12px; color: var(--app-brand); }
@media (max-width:900px) {
  .page { padding:12px; }
  .analysis summary span { display:block; margin:2px 0 0; font-size:12px; }
  .analysis { margin-top:8px; }
  .analysis summary { padding-top:6px; }
  .next-step { margin-top:8px; padding:8px 10px; }
  .next-actions { flex:1; min-width:min(240px,100%); }
  .next-actions .el-button { flex:1; }
  .next-text { font-size:13px; }
  .detail-filters { gap:8px; }
  .detail-card,.overview-card { padding:12px; }
  .conclusion-title { font-size:18px; }
  .continue-actions { margin:0; }
  .table-footer :deep(.el-pagination) { flex-wrap: wrap; max-width: 100%; gap: 8px; }
  .compact-coverage .req-meta { gap: 6px 12px; }
}
</style>
