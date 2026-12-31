<template>
  <div class="page web-runs">
    <ReviewReturn v-if="!detailVisible" />
    <FailureTriage v-if="detail && detailVisible && !stepsLoading && !detailError" ref="triage"
      kind="web" :run-id="detail.id" :project="detail.project_id" />
    <E2EGuide :step="4" :project="projects.find(item => item.id === projectId)" />
    <div class="toolbar">
      <ProjectFilter v-model="projectId" :default-scope="route.query.id ? 'all' : 'first'" @ready="onProjectsReady" />
      <el-input v-model="keyword" :disabled="projectId === null" clearable aria-label="搜索执行记录"
        placeholder="套件、环境、场景、原因或 #编号" style="width: min(100%, 276px)" maxlength="255"
        @keyup.enter="search" @clear="search">
        <template #append><el-button aria-label="搜索" :disabled="projectId === null" :icon="Search" @click="search" /></template>
      </el-input>
      <el-select v-if="projectId !== null" v-model="status" aria-label="按执行状态筛选" placeholder="全部执行状态"
        clearable :value-on-clear="''" style="width: 162px" @change="search">
        <el-option v-for="option in statuses" :key="option.value" :label="option.label" :value="option.value" />
      </el-select>
      <template v-if="projectId !== null">
      <el-button type="primary" @click="openCreate()">执行套件</el-button>
      <el-button @click="openCron()">定时回归</el-button>
      <el-button @click="load">刷新</el-button>
      <el-button v-if="recent && !visibleRows.some(item => item.id === recent?.id)" link type="primary"
        @click="showReport(recent.id, recent.project)">查看刚提交的报告 #{{ recent.id }}</el-button>
      <el-button v-if="pendingRows.length" :aria-pressed="onlyPending" :type="onlyPending ? 'warning' : 'default'"
        @click="onlyPending = !onlyPending">
        {{ onlyPending ? "显示本页全部" : "本页待核对 " + pendingRows.length }}
      </el-button>
      <span v-if="onlyPending && pendingRows.length" class="muted" role="status">仅显示本页 {{ pendingRows.length }} 条待核对记录，其他状态已隐藏。</span>
      <span v-else class="muted">报告里可查看失败步骤、预期与实际差异。请单独核对跳过的步骤和清理结果。</span>
      </template>
      <span v-else class="muted">确认项目范围后可查看记录和执行套件。</span>
    </div>

    <div v-if="stats" class="stats-row">
      <span>待审核 <b>{{ stats.pending_review }}</b></span>
      <span class="sep">·</span>
      <span>近30天执行 <b>{{ stats.runs_30d }}</b> 次</span>
      <span class="sep">·</span>
      <span title="按执行记录的主体结果统计。清理、跳过和证据完整性请在报告中另行核对。">主体通过率 <b>{{ stats.pass_rate_30d === null ? "—" : `${(stats.pass_rate_30d * 100).toFixed(1)}%` }}</b></span>
    </div>

    <el-alert v-if="listError" :title="items.length ? '刷新失败，保留上次读取的记录，请重试。' : '执行记录加载失败，请刷新后再核对。'" type="error" :closable="false" show-icon>
      <el-button link type="primary" @click="load">重新加载记录</el-button>
    </el-alert>
    <el-table v-if="projectId !== null" class="web-run-table" :show-header="!narrow" :data="visibleRows" v-loading="loading" size="small">
      <el-table-column prop="id" label="ID" :width="narrow ? 46 : 60" />
      <template v-if="!narrow">
        <el-table-column label="项目" min-width="130">
          <template #default="{ row }">
            <span>{{ row.project_name ?? "未归属" }}</span>
            <el-tag v-if="row.project_status === 'archived'" size="small" type="danger" style="margin-left: 6px">已归档</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="状态" width="110">
          <template #default="{ row }">
            <el-tag v-if="pendingEvidence(row)" :title="row.evidence_warning || '请查看执行证据'" type="warning" size="small">待核对</el-tag>
            <el-tag v-else :type="runStatusType(row.status)" size="small">{{ runStatusLabel(row.status) }}</el-tag>
            <el-tag v-if="row.residue" size="small" type="warning" style="margin-left: 4px">清理待查</el-tag>
            <el-tag v-if="row.execution_mode === 'regression'" size="small" type="warning" effect="plain" style="margin-left: 4px">回归</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="套件 / 环境" min-width="200">
          <template #default="{ row }">{{ runObject(row) }} · {{ envName(row) }}</template>
        </el-table-column>
        <el-table-column label="场景结果" width="210">
          <template #default="{ row }">
            <span class="muted">{{ row.passed_count }} 通过 / {{ row.failed_count }} 失败 / {{ row.error_count }} 异常</span>
            <span v-if="row.skipped_count" class="muted">（跳过 {{ row.skipped_count }}）</span>
          </template>
        </el-table-column>
        <el-table-column label="模式" width="110">
          <template #default="{ row }">
            <el-tag v-if="row.config_snapshot?.headless === false" size="small" type="warning" effect="plain">有头（调试）</el-tag>
            <el-tag v-else-if="row.config_snapshot?.headless === true" size="small" type="info" effect="plain">无头</el-tag>
            <span v-else class="muted">未知</span>
          </template>
        </el-table-column>
        <el-table-column label="耗时" width="100">
          <template #default="{ row }">{{ formatDuration(row.duration_ms) }}</template>
        </el-table-column>
        <el-table-column label="失败原因或核对提示" min-width="200" show-overflow-tooltip>
          <template #default="{ row }">{{ row.error_summary || row.evidence_warning || "—" }}</template>
        </el-table-column>
        <el-table-column label="开始时间" width="160">
          <template #default="{ row }">{{ formatTime(row.started_at) }}</template>
        </el-table-column>
      </template>
      <el-table-column :label="narrow ? '执行记录' : '操作'" :width="narrow ? undefined : 170" :fixed="!narrow && 'right'">
        <template #default="{ row }">
          <div v-if="narrow" class="web-run-row">
            <strong>{{ runObject(row) }} · {{ envName(row) }}</strong>
            <div>{{ row.project_name ?? "未归属" }}{{ row.project_status === "archived" ? "（已归档）" : "" }}</div>
            <div class="run-flags">
              <el-tag v-if="pendingEvidence(row)" type="warning" size="small">待核对</el-tag>
              <el-tag v-else :type="runStatusType(row.status)" size="small">{{ runStatusLabel(row.status) }}</el-tag>
              <el-tag v-if="row.residue" size="small" type="warning">清理待查</el-tag>
              <span v-if="row.execution_mode === 'regression'">回归</span>
              <span v-if="typeof row.config_snapshot?.headless === 'boolean'">{{ row.config_snapshot.headless ? "无头" : "有头（调试）" }}</span>
              <span>{{ formatDuration(row.duration_ms) }}</span>
            </div>
            <div>场景 {{ row.passed_count }} 通过 · {{ row.failed_count }} 失败 · {{ row.error_count }} 异常<span v-if="row.skipped_count"> · {{ row.skipped_count }} 跳过</span></div>
            <div v-if="row.error_summary || row.evidence_warning" class="web-run-warning">{{ row.error_summary || row.evidence_warning }}</div>
            <time v-if="row.started_at">{{ formatTime(row.started_at) }}</time>
          </div>
          <el-button link type="primary" @click="showReport(row.id, row.project_id)">查看报告</el-button>
          <el-button v-if="isActive(row.status)" link type="danger" @click="cancel(row)">取消</el-button>
          <el-button v-else link :disabled="!!retrying" @click="retry(row)">重跑</el-button>
        </template>
      </el-table-column>
      <template #empty>
        <span v-if="listError">未能读取执行记录</span>
        <el-empty v-else-if="!loading && (appliedKeyword || status)" description="没有匹配的执行记录" :image-size="70">
          <el-button @click="clearSearch">清空搜索</el-button>
        </el-empty>
        <el-empty v-else-if="!loading && items.length === 0" description="还没有执行记录——先配置测试环境、准备好场景与套件，再点「执行套件」" :image-size="70">
          <el-button @click="$router.push({ path: '/e2e/environments', query:{project_id:projectId} })">配置测试环境</el-button>
          <el-button type="primary" @click="openCreate()">执行套件</el-button>
        </el-empty>
      </template>
    </el-table>

    <el-pagination
      v-if="total > size"
      :current-page="page"
      :page-size="size"
      :total="total"
      :pager-count="narrow ? 5 : 7" :layout="narrow ? 'prev,pager,next' : 'prev,pager,next,total'"
      style="margin-top: 12px; justify-content: flex-end"
      @current-change="changePage"
    />

    <el-dialog v-model="createVisible" title="执行套件" width="min(730px, 95vw)" top="4vh" destroy-on-close :close-on-click-modal="!creating" :show-close="!creating" :close-on-press-escape="!creating">
      <el-form :label-position="narrow ? 'top' : 'right'" label-width="110px" :disabled="creating">
        <WebRunTargets v-if="createVisible" :project="projectId" :projects="projects"
          :preferred-suite="preferredSuite" :preferred-environment="preferredEnvironment"
          :auto-only="!preferredSuite" @targets="chooseTargets" />
        <el-form-item label="执行模式">
          <div style="width: 100%">
            <el-select v-model="createForm.execution_mode" style="width: 100%">
              <el-option label="冒烟（关键路径，不执行循环）" value="smoke" />
              <el-option label="回归（完整流程，含循环）" value="regression" />
            </el-select>
            <div class="muted" style="line-height: 1.6; margin-top: 4px">
              执行模式是本次执行的策略（与场景本身无关）；写操作仍受隔离沙箱门禁约束。
            </div>
          </div>
        </el-form-item>
        <details class="run-options">
          <summary>运行选项 · {{ createForm.continueOnFailure ? '失败继续' : '首个失败停止' }} · {{ createForm.headless ? '后台运行' : '显示浏览器' }}</summary>
        <el-form-item label="失败继续">
          <el-switch v-model="createForm.continueOnFailure" />
          <span class="muted" style="margin-left: 8px">关闭后首个失败即停止</span>
        </el-form-item>
        <el-form-item label="浏览器运行模式">
          <div style="width: 100%">
            <div style="display: flex; align-items: center; gap: 10px">
              <el-switch v-model="createForm.headless" />
              <span :style="{ color: createForm.headless ? 'var(--app-text-primary)' : 'var(--app-warning-text)', fontWeight: 500 }">
                {{ createForm.headless ? "无头模式（后台运行，不显示浏览器窗口）" : "有头模式（显示浏览器窗口，调试用）" }}
              </span>
            </div>
            <div class="muted" style="line-height: 1.6; margin-top: 4px">
              默认开启无头模式。关闭后将显示浏览器窗口，适用于测试调试；仅本次执行生效，不影响后续任务默认配置。
            </div>
          </div>
        </el-form-item>
        </details>
      </el-form>
      <WebRunPreview v-if="createVisible" ref="preflight" :suite-id="createForm.suite_id" :env-id="createForm.environment_id"
        :mode="createForm.execution_mode" :locked="creating" @ready="preflightKey = $event" @review="reviewScenario" />
      <template #footer>
        <el-button :disabled="creating" @click="createVisible = false">取消</el-button>
        <el-button type="primary" :loading="creating" :disabled="!preflightKey" @click="create">执行</el-button>
      </template>
    </el-dialog>

    <el-drawer :model-value="detailVisible" :title="`执行报告 #${target?.id ?? ''}`" class="review-drawer"
      size="min(840px, 100vw)" @close="dismissReport">
      <ReviewReturn />
      <div ref="reportTop" />
      <el-alert v-if="detailError" type="error" :title="detailError" show-icon :closable="false">
        <el-button size="small" @click="reloadReport">重新加载报告</el-button>
      </el-alert>
      <p v-else-if="!detail && stepsLoading" role="status">正在读取执行报告…</p>
      <nav v-if="retrySource || returnRun" class="report-links" aria-label="重跑记录">
        <el-button v-if="returnRun" link type="primary" @click="viewRelated(returnRun, true)">返回重跑 #{{ returnRun }}</el-button>
        <el-button v-if="retrySource" link type="primary" @click="viewRelated(retrySource.parent)">查看原报告 #{{ retrySource.parent }}</el-button>
        <el-button v-if="retrySource?.root" link type="primary" @click="viewRelated(retrySource.root)">最早可追溯 #{{ retrySource.root }}</el-button>
      </nav>
      <template v-if="detail">
        <section v-if="isActive(detail.status)" class="run-progress" aria-label="执行进度" role="status">
          <div>
            <strong>{{ detail.cancel_requested_at ? "正在取消" : runStatusLabel(detail.status) }}</strong>
            <span>已处理 {{ detail.completed }} / {{ detail.total_count }} 个场景</span>
          </div>
          <el-progress :percentage="progressPercent" :show-text="false" :stroke-width="6" />
          <p v-if="reconnecting || detailError" class="cleanup-warning">{{ reconnecting ? "连接暂时中断，正在重试。" : "上方为最近一次读取的进度。" }}</p>
          <p v-else>进度自动更新，包含跳过的场景。执行结束后将显示步骤、清理结果和证据。</p>
        </section>
        <p v-if="askedForStep && !focusedIssue && !stepsLoading && !detailError" role="alert" class="cleanup-warning">
          所选失败步骤与本次执行不符，请从下方步骤表核对。</p>
        <section v-if="firstIssue" class="step-focus" :class="{ skipped: skippedIssue }" aria-label="步骤定位" role="status">
          <strong>{{ issueTitle }} · 场景 #{{ firstIssue.scenario_id }} · {{ stepPosition(firstIssue) }}</strong>
          <span>{{ e2eActionLabel(firstIssue.action.replace("cleanup:", "")) }} {{ firstIssue.error_code }}</span>
          <template v-if="skippedIssue">
            <p><b v-if="branch">{{ branch.trigger }}。</b>{{ skipExplanation(firstIssue) }}</p>
            <template v-if="branch">
              <div class="step-neighbors">
                <span v-for="s in branch.neighbors" :key="s.id">第 {{ s.step_index + 1 }} 步 · {{ e2eActionLabel(s.action) }} · {{ e2eStepStatusLabel(s.status) }}</span>
              </div>
              <p><template v-if="branch.laterCheck">后续第 {{ branch.laterCheck.step_index + 1 }} 步的断言通过，</template>本步仍未验证。若必须执行，请核对触发条件和准备数据。</p>
            </template>
            <p v-else>请对照执行计划核实跳过原因，本步仍未验证。</p>
          </template>
          <template v-else-if="explainVisibility(firstIssue)">
            <p>{{ explainVisibility(firstIssue) }}</p>
            <details v-if="firstIssue.error_message" class="step-log">
              <summary>原始错误</summary>
              {{ firstIssue.error_message }}
            </details>
          </template>
          <p v-else-if="comparison(firstIssue)" class="comparison">{{ comparison(firstIssue) }}</p>
          <p v-else>{{ firstIssue.error_message || "没有可用的差异记录，请核对截图和回放。" }}</p>
          <div class="step-actions">
            <el-button v-if="editTarget" type="primary" size="small" @click="editFailure">
              {{ editTarget.child !== undefined ? "修改子步骤 " + (editTarget.child + 1) :
                (editTarget.cleanup ? "修改清理第 " : "修改第 ") + (editTarget.index + 1) + " 步" }}
            </el-button>
            <el-button v-if="['failed','error'].includes(firstIssue.status)" :type="editTarget ? 'default' : 'primary'" size="small" @click="triage?.open(firstIssue.id)">排查失败</el-button>
            <el-button size="small" @click="locateFailure">{{ skippedIssue ? "定位到跳过步骤" : "定位到失败步骤" }}</el-button>
            <a v-if="!skippedIssue && screenshot" :href="e2eArtifactUrl(detail.id, screenshot.id)" target="_blank" rel="noopener">查看本次截图</a>
          </div>
        </section>
        <section v-if="countProblems.length" class="step-focus skipped" aria-label="数量证据">
          <strong>有 {{ countProblems.length }} 条数量检查需要复核</strong>
          <p v-for="item in countProblems.slice(0, 3)" :key="item.row.id">场景 #{{ item.row.scenario_id }} · {{ stepPosition(item.row) }} · {{ item.message }}</p>
          <el-button size="small" @click="locateCounts">定位到数量记录</el-button>
        </section>
        <el-descriptions class="run-facts" :column="narrow ? 1 : 2" size="small" border>
          <el-descriptions-item label="状态">
            <el-tag v-if="detail.status === 'passed' && (stepsLoading || detailError || detailWarning)" type="warning" size="small">
              {{ stepsLoading ? "正在核对" : "待核对" }}
            </el-tag>
            <el-tag v-else :type="runStatusType(detail.status)" size="small">{{ runStatusLabel(detail.status) }}</el-tag>
          </el-descriptions-item>
          <el-descriptions-item label="项目">
            <span>{{ detail.project_name ?? "未归属" }}</span>
            <el-tag v-if="detail.project_status === 'archived'" size="small" type="danger" style="margin-left: 6px">已归档</el-tag>
          </el-descriptions-item>
          <el-descriptions-item label="执行对象">{{ detail.suite_id ? runObject(detail) : sourceRows[0]?.scenario_name || "单场景执行" }}</el-descriptions-item>
          <el-descriptions-item label="环境">{{ envName(detail) }}</el-descriptions-item>
          <el-descriptions-item v-if="!isActive(detail.status)" label="耗时">{{ formatDuration(detail.duration_ms) }}</el-descriptions-item>
          <el-descriptions-item v-if="!isActive(detail.status)" label="场景通过 / 失败 / 异常">{{ detail.passed_count }} / {{ detail.failed_count }} / {{ detail.error_count }}</el-descriptions-item>
          <el-descriptions-item v-if="!isActive(detail.status)" label="进度">{{ detail.completed ?? 0 }} / {{ detail.total_count }}</el-descriptions-item>
          <el-descriptions-item v-if="!isActive(detail.status)" label="跳过">
            {{ detail.skipped_count }} 个场景 · {{ stepsLoading || detailError ? "步骤数待核对" : skippedSteps + " 个步骤" }}
            <span v-if="detail.suite_skipped || detail.run_skipped" class="muted">
              （套件 {{ detail.suite_skipped ?? 0 }} / 失败 {{ detail.run_skipped ?? 0 }}）
            </span>
          </el-descriptions-item>
          <el-descriptions-item v-if="detail.cancelled" label="取消">{{ detail.cancelled }}</el-descriptions-item>
          <el-descriptions-item v-if="detail.phase_breakdown && !isActive(detail.status)" label="阶段" :span="2">
            <span class="muted">
              前置 {{ detail.phase_breakdown.setup?.passed ?? 0 }} 过 / {{ detail.phase_breakdown.setup?.failed ?? 0 }} 败 ·
              主体 {{ detail.phase_breakdown.main?.passed ?? 0 }} 过 / {{ detail.phase_breakdown.main?.failed ?? 0 }} 败 ·
              链路清理 {{ detail.phase_breakdown.teardown?.passed ?? 0 }} 过 / {{ detail.phase_breakdown.teardown?.failed ?? 0 }} 败
            </span>
          </el-descriptions-item>
          <el-descriptions-item v-if="detail.residue" label="残留" :span="2">
            <span class="cleanup-warning">未能确认清理结果。请先回查测试数据，再决定是否重跑。</span>
          </el-descriptions-item>
          <el-descriptions-item label="浏览器模式">
            <el-tag v-if="detail.config_snapshot?.headless === false" size="small" type="warning" effect="plain">有头（调试）</el-tag>
            <el-tag v-else-if="detail.config_snapshot?.headless === true" size="small" type="info" effect="plain">无头</el-tag>
            <span v-else class="muted">未知（历史记录）</span>
          </el-descriptions-item>
          <el-descriptions-item label="执行模式">
            <el-tag size="small" :type="detail.execution_mode === 'regression' ? 'warning' : 'info'" effect="plain">
              {{ e2eModeLabel(detail.execution_mode || "smoke") }}
            </el-tag>
          </el-descriptions-item>
          <el-descriptions-item v-if="!isActive(detail.status)" label="失败原因摘要" :span="2">{{ detail.error_summary || "—" }}</el-descriptions-item>
        </el-descriptions>

        <el-divider content-position="left">来源追溯（执行时冻结）</el-divider>
        <div v-if="sourceRows.length" style="margin-bottom: 8px">
          <el-table :data="sourceRows" size="small">
            <el-table-column label="场景" min-width="180">
              <template #default="{ row }">
                <div>{{ row.scenario_name }}</div>
                <router-link v-if="sourceId(row.scenario_id)" class="el-link el-link--primary" :to="{ path: '/e2e/scenarios', query: { scenario_id: sourceId(row.scenario_id) } }">打开当前场景</router-link>
              </template>
            </el-table-column>
            <el-table-column label="来源" min-width="320">
              <template #default="{ row }">
                <div v-if="row.source?.test_case?.id || row.source?.requirement?.id || row.source?.test_point?.id">用例 #{{ row.source.test_case?.id ?? "-" }} {{ row.source.test_case?.title || "" }}
                  <span class="muted">（v{{ row.source.test_case?.version ?? "-" }}）</span>
                  · 需求 #{{ row.source.requirement?.id ?? "-" }} · 测试点 #{{ row.source.test_point?.id ?? "-" }}
                  <div style="display: flex; gap: 12px; flex-wrap: wrap; margin-top: 4px">
                    <router-link v-if="sourceId(row.source.test_case?.id)" class="el-link el-link--primary" :to="{ path: '/testcases', query: { case_id: sourceId(row.source.test_case.id) } }">打开当前用例</router-link>
                    <router-link v-if="sourceId(row.source.requirement?.id)" class="el-link el-link--primary" :to="{ path: '/requirements', query: { requirement_id: sourceId(row.source.requirement.id) } }">打开当前需求</router-link>
                    <router-link v-if="sourceId(row.source.test_point?.id)" class="el-link el-link--primary" :to="{ path: '/testpoints', query: { testpoint_id: sourceId(row.source.test_point.id) } }">打开当前测试点</router-link>
                  </div>
                </div>
                <span v-else class="muted">没有关联用例或需求</span>
              </template>
            </el-table-column>
          </el-table>
          <div class="muted" style="font-size: 12px; margin-top: 6px">以上为执行时记录；链接打开当前资产，内容和版本可能已变化。已删除资产会在目标页面提示。</div>
        </div>
        <div v-else class="muted" style="margin-bottom: 8px">历史执行未记录来源（方案 57 之前的执行记录）</div>

        <!-- 47 号 U2：按终态轻量「下一步」引导（不改状态机、无持久化、紧凑一行） -->
        <el-alert v-if="nextStep" :type="nextStep.type" :closable="false" show-icon style="margin: 12px 0">
          <template #title>
            <span class="muted" style="font-weight: normal">下一步建议：</span>{{ nextStep.text }}
          </template>
          <div v-if="nextStep.actions.length" style="margin-top: 6px">
            <el-button
              v-for="action in nextStep.actions"
              :key="action.label"
              size="small"
              :type="action.type"
              plain
              @click="action.run()"
            >
              {{ action.label }}
            </el-button>
          </div>
        </el-alert>

        <template v-if="!isActive(detail.status) && !detailError">
        <div v-if="!stepsLoading && (detail.status === 'failed' || detail.status === 'error')" style="margin: 12px 0">
          <el-button type="warning" :loading="analyzing" @click="analyze">AI 辅助分析失败原因</el-button>
          <p class="muted">整次执行分析仅发送步骤编号、动作、状态、错误码和事件计数。排查单条记录可先用本机建议。</p>
          <el-alert
            v-if="analysis"
            type="warning"
            :closable="false"
            style="margin-top: 8px"
            :title="analysis.summary?.startsWith('AI 分析不可用') ? analysis.summary : `${analysis.summary || '分析结果'}（置信度 ${(analysis.confidence ?? 0) * 100}%）`"
          >
            <details v-if="analysis.evidence?.length"><summary>核对分析依据</summary>
              <div v-for="(fact,n) in analysis.evidence" :key="n">{{fact}}</div>
            </details>
            <template v-if="analysis.possible_causes?.length">
              <div style="font-size: 12px; line-height: 1.8">可能原因：</div>
              <div v-for="cause in analysis.possible_causes" :key="cause" style="font-size: 12px">· {{ cause }}</div>
            </template>
            <div v-if="analysis.recommendation" style="font-size: 12px; margin-top: 4px">建议：{{ analysis.recommendation }}</div>
            <div style="font-size: 12px; color: var(--app-text-secondary); margin-top: 4px">AI 分析仅供参考，不改变执行结果</div>
          </el-alert>
        </div>

        <div ref="stepHeading" tabindex="-1" />
        <el-divider content-position="left">步骤结果（每个动作是否真的生效）</el-divider>
        <div style="margin-bottom: 8px; display: flex; align-items: center; gap: 12px">
          <el-switch v-model="onlyFailedSteps" size="small" />
          <span style="font-size: 12px; color: var(--app-text-secondary)">仅看失败、未执行和证据异常</span>
          <span v-if="onlyFailedSteps" style="font-size: 12px">
            共 {{ failedStepItems.length }} 条（全部 {{ stepItems.length }} 条）
          </span>
        </div>
        <el-table :row-class-name="highlightIssue" :data="onlyFailedSteps ? failedStepItems : stepItems" size="small" v-loading="stepsLoading">
          <template v-if="!narrow">
            <el-table-column prop="scenario_id" label="场景" width="70" />
            <el-table-column label="位置" min-width="124">
              <template #default="{ row }">{{ stepPosition(row) }}</template>
            </el-table-column>
            <el-table-column label="动作" width="150">
              <template #default="{ row }">
                {{ row.action === "cleanup:result" ? "清理结果" : e2eActionLabel(row.action.replace("cleanup:", "")) }}
              </template>
            </el-table-column>
            <el-table-column label="状态" width="100">
              <template #default="{ row }">
                <el-tag v-if="countMessages.has(row.id)" type="warning" size="small">需复核</el-tag>
                <el-tag v-else :type="e2eStepStatusType(row.status)" size="small">
                  {{ e2eStepStatusLabel(row.status) }}
                </el-tag>
              </template>
            </el-table-column>
            <el-table-column prop="error_code" label="错误码" width="100" />
          </template>
          <el-table-column :label="narrow ? '步骤与实际差异' : '实际差异与错误'" min-width="205">
            <template #default="{ row }">
              <div v-if="narrow" class="web-run-row">
                <div class="run-flags">
                  <strong>{{ stepPosition(row) }}</strong>
                  <el-tag v-if="countMessages.has(row.id)" type="warning" size="small">需复核</el-tag>
                  <el-tag v-else :type="e2eStepStatusType(row.status)" size="small">{{ e2eStepStatusLabel(row.status) }}</el-tag>
                </div>
                <span>场景 #{{ row.scenario_id }} · {{ row.action === "cleanup:result" ? "清理结果" : e2eActionLabel(row.action.replace("cleanup:", "")) }}</span>
                <span v-if="row.error_code">{{ row.error_code }}</span>
              </div>
              <el-button v-if="['failed','error'].includes(row.status)" link type="primary" @click="triage?.open(row.id)">排查本步 #{{row.id}}</el-button>
              <div v-if="countMessages.has(row.id)" class="comparison">{{ countMessages.get(row.id) }}</div>
              <div v-else-if="comparison(row)" class="comparison">{{ comparison(row) }}</div>
              <span v-if="row.error_message || (!countMessages.has(row.id) && !comparison(row) && (!narrow || skipExplanation(row)))">{{ row.error_message || skipExplanation(row) || "—" }}</span>
            </template>
          </el-table-column>
        </el-table>

        <el-divider content-position="left">执行证据（失败时的页面截图与操作回放）</el-divider>
        <el-table :data="artifactItems" size="small" v-loading="stepsLoading">
          <el-table-column prop="artifact_type" label="类型" width="120">
            <template #default="{ row }">
              <el-tag size="small">{{ artifactTypeLabel(row.artifact_type) }}</el-tag>
            </template>
          </el-table-column>
          <el-table-column prop="file_size" label="大小" width="100">
            <template #default="{ row }">{{ formatBytes(row.file_size) }}</template>
          </el-table-column>
          <el-table-column label="操作" width="120">
            <template #default="{ row }">
              <a :href="e2eArtifactUrl(detail!.id, row.id)" target="_blank">下载查看</a>
            </template>
          </el-table-column>
        </el-table>
        </template>
      </template>
      <template #footer>
        <el-button v-if="detail && isActive(detail.status) && !detailError" type="danger" :loading="cancelling === detail.id"
          :disabled="!!detail.cancel_requested_at" @click="cancel(detail)">{{ detail.cancel_requested_at ? "已请求取消" : "取消执行" }}</el-button>
        <el-button v-else-if="detail && !stepsLoading && !detailError" :loading="!!retrying" @click="retry(detail)">重跑</el-button>
      </template>
    </el-drawer>

    <!-- 定时回归（47 号 U1）：cron 命令生成器——无调度表/线程，只生成可复制、可运维的本机命令 -->
    <el-dialog v-model="retryVisible" :title="'核对重跑范围 · 原报告 #' + retryRow?.id"
      width="min(680px, 96vw)" top="3vh" class="web-retry-dialog" destroy-on-close
      :show-close="!retrying" :close-on-press-escape="!retrying" :close-on-click-modal="false">
      <WebRunPreview v-if="retryVisible && retryRow" ref="retryPreview" :retry-run="retryRow"
        :env-id="retryRow.environment_id" :mode="retryRow.execution_mode" :locked="!!retrying"
        @ready="retryKey = $event" @review="reviewRetryScenario" />
      <template #footer>
        <span v-if="retryVisible && retryPreview?.retryCount" class="retry-total" role="status">将重跑 {{ retryPreview.retryCount }} 项</span>
        <el-button :disabled="!!retrying" @click="retryVisible = false">取消</el-button>
        <el-button type="primary" :loading="!!retrying" :disabled="!retryKey" @click="confirmRetry">确认重跑</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="cronVisible" title="定时回归（生成 cron 命令）" width="min(720px, 94vw)" top="3vh" destroy-on-close>
      <el-form label-width="110px" :label-position="narrow ? 'top' : 'right'">
        <WebRunTargets v-if="cronVisible" :project="projectId" :projects="projects"
          :preferred-suite="cronSuite" @targets="chooseCronTargets" />
        <el-form-item label="浏览器模式">
          <div style="width: 100%">
            <el-switch v-model="cronForm.headless" />
            <span class="muted" style="margin-left: 10px">{{ cronForm.headless ? "无头（推荐，后台运行）" : "有头（显示浏览器窗口，仅调试）" }}</span>
          </div>
        </el-form-item>
        <WebRunPreview v-if="cronVisible" :suite-id="cronForm.suite_id" :env-id="cronForm.environment_id"
          mode="regression" :locked="false" @ready="cronKey = $event" @review="reviewCron" />
        <p class="muted">命令将执行完整回归（含循环）。套件、场景或环境变更后请重新生成。这里只生成命令，不会自动安排执行。</p>
        <el-form-item label="执行命令">
          <el-input :model-value="cronCurl" type="textarea" :rows="3" readonly style="width: 100%" />
          <div style="width: 100%">
            <el-button size="small" type="primary" plain :disabled="!cronPayload" @click="copyText(cronCurl, 'curl 命令')">复制 curl 命令</el-button>
          </div>
        </el-form-item>
        <el-form-item label="crontab 行">
          <el-input :model-value="cronLine" type="textarea" :rows="3" readonly style="width: 100%" />
          <div style="width: 100%">
            <el-button size="small" type="primary" plain :disabled="!cronPayload" @click="copyText(cronLine, 'crontab 行')">复制 crontab 行</el-button>
          </div>
        </el-form-item>
      </el-form>
      <el-alert type="info" :closable="false" show-icon style="margin-bottom: 8px">
        <template #title>使用说明</template>
        <div style="font-size: 12px; line-height: 1.8">
          1. 把 crontab 行加入 <code>crontab -e</code>（时间按本机时区，示例为工作日 9:00，可自行修改）；<br />
          2. 平台必须保持运行（<code>{{ platformOrigin }}</code>），cron 在本机执行；<br />
          3. 命令里 <b>不含任何 API Key / 密码 / 登录凭据</b>，只是本机回环调用；<br />
          4. 并发闸=1：若触发时已有执行在跑，接口返回 429，<b>本次不创建任务</b>，cron 会在下一个周期再次触发（不做自动重试，避免重复执行）；<br />
          5. 会修改数据的场景只能在「沙箱·可写」环境执行，否则服务端会拒绝（与手动执行同一道门禁）；<br />
          6. 执行日志追加写入 <code>~/{{ cronLogName }}</code>（不覆盖），非 2xx 时 curl 以非零码退出（<code>--fail</code>）。
        </div>
      </el-alert>
      <template #footer>
        <el-button @click="cronVisible = false">关闭</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import ReviewReturn from "@/components/ReviewReturn.vue";
import FailureTriage from "@/components/FailureTriage.vue";
import { useNarrowLayout } from "@/composables/useNarrowLayout";
import "@/styles/asset-review.css";
import { computed, nextTick, onUnmounted, reactive, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import { isActive, useWebRunReport } from "@/composables/useWebRunReport";
import { ElMessage } from "element-plus";
import { editableFailure, explainVisibility, firstFailedStep, firstSkippedStep, pendingEvidence, skipExplanation, skipContext, countIssues, comparison, stepPosition, evidenceWarning } from "@/utils/webRunEvidence";
import WebRunPreview from "@/components/WebRunPreview.vue";
import { Search } from "lucide-vue-next";
import WebRunTargets from "@/components/WebRunTargets.vue";
import E2EGuide from "@/components/E2EGuide.vue";
import ProjectFilter from "@/components/ProjectFilter.vue";
import { e2eActionLabel, e2eModeLabel, e2eRunStatusLabel, e2eRunStatusType, e2eStepStatusLabel, e2eStepStatusType } from "@/utils/labels";
import {
  type E2ERun,
  type E2ERunRow,
  type E2ERunStats,
  type E2EStepResult,
  type E2ESuiteChoice,
  cancelE2eRun,
  createE2eRun,
  e2eArtifactUrl,
  e2eRunStats,
  listE2eRuns,
  retryE2eRun,
} from "@/api/e2e";
import { type Project } from "@/api/projects";
import { formatDateTime } from "@/utils/datetime";

const platformOrigin = window.location.origin;
const cronLogName = `e2e-regress-${window.location.port || "local"}.log`;
const narrow = useNarrowLayout(900);
let scopeReady = false;
let disposed = false;
const projectId = ref<number | null>(null);
const projects = ref<Project[]>([]);
const route = useRoute();
const router = useRouter();
const statuses = [
  { value:"failed", label:"执行失败" }, { value:"error", label:"执行异常" },
  { value:"passed", label:"主体通过" }, { value:"running", label:"执行中" },
  { value:"queued", label:"排队中" }, { value:"preparing", label:"准备中" },
  { value:"cancelled", label:"已取消" }, { value:"interrupted", label:"已中断" },
];
const status = ref(statuses.find(s => s.value === route.query.status)?.value || "");
const keyword = ref(typeof route.query.keyword === "string" ? route.query.keyword.trim().slice(0, 255) : "");
const appliedKeyword = ref(keyword.value);
const stats = ref<E2ERunStats | null>(null);
const items = ref<E2ERunRow[]>([]);
const onlyPending = ref(false);
const pendingRows = computed(() => items.value.filter(pendingEvidence));
const visibleRows = computed(() => onlyPending.value && pendingRows.value.length ? pendingRows.value : items.value);
watch(pendingRows, rows => { if (!rows.length) onlyPending.value = false; });
const total = ref(0);
const page = ref(Math.min(1000, sourceId(route.query.page) ?? 1));
const size = ref(20);
const loading = ref(true);
const listError = ref(false);
const creating = ref(false);
const createVisible = ref(false);
const {
  target, detailVisible, detail, stepsLoading, detailError, reconnecting, stepItems, artifactItems,
  analysis, analyzing, analyze, readReport, closeReport, retrySource,
} = useWebRunReport(refreshRecords);
const retrying = ref(0);
const retryVisible = ref(false);
const retryPreview = ref<InstanceType<typeof WebRunPreview>>();
const retryKey = ref<string | null>(null);
const retryRow = ref<E2ERun>();
watch([projectId, target], () => { retryVisible.value = false; }, { flush: "sync" });
watch(retryVisible, () => { retryKey.value = null; }, { flush: "sync" });
const cancelling = ref(0);
const reportTop = ref<HTMLElement>();
const returnRun = ref<number>();
const recent = ref<{ id: number; project?: number | null }>();
const progressPercent = computed(() => {
  const run = detail.value;
  return run?.total_count ? Math.floor(100 * run.completed / run.total_count) : 0;
});
/** 报告步骤表「仅看失败/未执行」过滤 */
const triage=ref<InstanceType<typeof FailureTriage>>();
const onlyFailedSteps = ref(false);
const skippedSteps = computed(() => stepItems.value.filter(row => row.status === "skipped").length);
const countProblems = computed(() => detail.value ? countIssues(detail.value, stepItems.value) : []);
const countMessages = computed(() => new Map(countProblems.value.map(item => [item.row.id, item.message])));
const failedStepItems = computed(() => stepItems.value.filter(row => row.status !== "passed" || countMessages.value.has(row.id)));
const stepHeading = ref<HTMLElement>();
const focusScenario = computed(() => {
  const sid = Number(route.query.scenario_id);
  return Number(route.query.id) === detail.value?.id && Number.isSafeInteger(sid) && sid > 0 ? sid : 0;
});
const askedForStep = computed(()=>route.query.step_result!==undefined && Number(route.query.id)===detail.value?.id);
const focusedIssue = computed(()=>{
  if(!askedForStep.value || !focusScenario.value || route.query.project_id!==String(detail.value?.project_id??-1))return;
  const id=sourceId(route.query.step_result);
  return stepItems.value.find(s=>s.id===id && s.scenario_id===focusScenario.value && ["failed","error"].includes(s.status));
});
const firstIssue = computed(() => askedForStep.value ? focusedIssue.value : firstFailedStep(stepItems.value, focusScenario.value) ??
  (detail.value?.status === "passed" ? firstSkippedStep(stepItems.value, focusScenario.value) : undefined));
const editTarget = computed(() => {
  const run = detail.value;
  if (!run || !firstIssue.value || detailError.value || stepsLoading.value || run.id !== target.value?.id) return;
  return editableFailure(run, stepItems.value, firstIssue.value.id);
});
const screenshot = computed(() => {
  const shots = artifactItems.value.filter(item => item.artifact_type === "SCREENSHOT");
  return shots.length === 1 ? shots[0] : undefined;
});
function editFailure() {
  const target = editTarget.value;
  if (!target) return;
  void router.push({ path: "/e2e/scenarios", query: {
    project_id: target.project ?? -1, scenario_id: target.sceneId, from_run: target.runId, step_result: target.resultId,
  } });
}
const skippedIssue = computed(() => firstIssue.value?.status === "skipped");
const branch = computed(() => detail.value && firstIssue.value && skippedIssue.value
  ? skipContext(detail.value, stepItems.value, firstIssue.value) : null);
const issueTitle = computed(() => {
  if (focusedIssue.value) return "已定位步骤记录 #"+focusedIssue.value.id;
  if (skippedIssue.value) return "步骤已跳过";
  if (firstIssue.value?.action.startsWith("cleanup:") || firstIssue.value?.phase === "teardown") return "清理失败";
  return focusScenario.value ? "关联场景失败" : "首个失败步骤";
});
const detailWarning = computed(() => detail.value ? evidenceWarning(detail.value, stepItems.value) : "");
const highlightIssue = ({ row }: {row: E2EStepResult}) => firstIssue.value?.id === row.id ? "first-issue" :
  countMessages.value.has(row.id) ? "count-issue" : "";
function locateCounts() {
  locateRow(".count-issue");
}
function locateFailure() {
  locateRow(".first-issue");
}
function locateRow(selector: string) {
  onlyFailedSteps.value = true;
  nextTick(() => {
    const heading = stepHeading.value;
    heading?.focus({preventScroll:true});
    (heading?.parentElement?.querySelector(selector) ?? heading)?.scrollIntoView({block:"center"});
  });
}
const selectedSuite = ref<E2ESuiteChoice>();
const selectedEnvironment = ref<E2ESuiteChoice>();
const sourceRows = computed(() => {
  const snapshot = detail.value?.scenario_snapshot || [];
  return snapshot.map((item) => ({
    scenario_id: item.scenario_id,
    scenario_name: String(item.name || `场景 #${item.scenario_id}`),
    source: item.source as Record<string, any> | undefined,
  }));
});

function sourceId(value: unknown): number | null {
  const id = typeof value === "number" ? value : typeof value === "string" && /^[1-9]\d*$/.test(value) ? Number(value) : NaN;
  return Number.isSafeInteger(id) && id > 0 ? id : null;
}

let pollTimer: ReturnType<typeof setTimeout> | null = null;

const createForm = reactive<{ suite_id: number | null; environment_id: number | null; continueOnFailure: boolean; headless: boolean; execution_mode: string }>({
  suite_id: null,
  environment_id: null,
  continueOnFailure: true,
  headless: true,
  execution_mode: "smoke",
});



// ---------------------------------------------------------------- 47 号 U1：定时回归（cron 命令生成器）
const cronVisible = ref(false);
const cronForm = reactive<{ suite_id: number | null; environment_id: number | null; headless: boolean }>({
  suite_id: null,
  environment_id: null,
  headless: true,
});

const cronKey = ref<string | null>(null);
const cronSuite = ref<number>();
function chooseCronTargets(suite?: E2ESuiteChoice, env?: E2ESuiteChoice) {
  cronForm.suite_id = suite?.id ?? null;
  cronForm.environment_id = env?.id ?? null;
}
function reviewCron(id: number) {
  void router.push({ path: "/e2e/scenarios", query: {
    project_id: projectId.value, scenario_id: id, review_suite: cronForm.suite_id,
    check_env: cronForm.environment_id, check_mode: "regression", check_browser: cronForm.headless ? undefined : "1",
  } });
}

const cronPayload = computed(() => {
  if (!cronForm.suite_id || !cronForm.environment_id || !cronKey.value) return "";
  return JSON.stringify({
    suite_id: cronForm.suite_id,
    environment_id: cronForm.environment_id,
    execution_mode: "regression", preflight_key: cronKey.value,
    config: { headless: cronForm.headless },
  });
});

/** 单行 curl：先手动跑一遍验证；--fail 保证非 2xx 非零退出码 */
const cronCurl = computed(() => {
  if (!cronPayload.value) return "请先选择套件和环境，并通过执行前检查";
  return `curl -sS --fail --max-time 60 -w '\\nHTTP %{http_code}\\n' -X POST ${platformOrigin}/api/e2e/runs -H 'Content-Type: application/json' -d '${cronPayload.value}'`;
});

/** crontab 行：日志追加不覆盖；% 转义；失败以非零退出码记录；无自动重试（防重复创建） */
const cronLine = computed(() => {
  if (!cronPayload.value) return "请先选择套件和环境，并通过执行前检查";
  const escaped = cronPayload.value.replace(/'/g, "'\\''");
  return `0 9 * * 1-5 curl -sS --fail --max-time 60 -X POST ${platformOrigin}/api/e2e/runs -H 'Content-Type: application/json' -d '${escaped}' -o /tmp/${cronLogName}; code=$?; echo "$(date '+\\%F \\%T') exit=$code $(tail -c 300 /tmp/${cronLogName})" >> ~/${cronLogName}`;
});

function openCron(preselectSuiteId = 0) {
  cronForm.headless = true;
  cronSuite.value = preselectSuiteId || undefined;
  cronKey.value = null;
  chooseCronTargets();
  cronVisible.value = true;
}

async function copyText(text: string, label: string) {
  if (!text || !cronPayload.value) return;
  try {
    await navigator.clipboard.writeText(text);
    ElMessage.success(`${label}已复制到剪贴板`);
  } catch {
    ElMessage.warning("复制失败：请手动选中文本框内容复制");
  }
}

// ---------------------------------------------------------------- 47 号 U2：按终态的「下一步」轻量引导
const nextStep = computed<
  | {
      type: "success" | "warning" | "error" | "info";
      text: string;
      actions: { label: string; type: "primary" | "warning" | "info"; run: () => void }[];
    }
  | null
>(() => {
  if (!detail.value || stepsLoading.value || detailError.value) return null;
  const status = detail.value.status;
  if (isActive(status)) return null; // 运行中：不显示终态引导
  if (status === "cancelled") {
    return { type: "info", text: "本次执行已取消（清理步骤已尽力执行）。", actions: [] };
  }
  if (status === "passed" && detailWarning.value) {
    return {type:"warning", text:detailWarning.value, actions:[]};
  }
  if (status === "passed") {
    return {
      type: "success",
      text: detail.value.suite_id ? "本次回归通过。可以把这条业务链加入定时回归，让它按固定时间自动重跑。" :
        "本次回归通过。可在测试套件中复用这个场景。",
      actions: detail.value.suite_id
        ? [{ label: "配置定时回归", type: "primary", run: () => openCron(detail.value!.suite_id) }]
        : [],
    };
  }
  if (status === "failed") {
    return {
      type: "warning",
      text: firstIssue.value ? "对照失败步骤和截图，核实数据与断言后再决定是否重跑。" :
        "没有找到对应的失败步骤，先查执行摘要和原始记录。",
      actions: [],
    };
  }
  if (status === "error") {
    return {
      type: "error",
      text: "执行未正常完成。请先查看失败原因摘要和运行环境，再使用 AI 辅助排查。",
      actions: [],
    };
  }
  return null; // interrupted 等未知终态：中性展示，不推断原因
});

function runStatusLabel(status: string) {
  return e2eRunStatusLabel(status);
}

function runStatusType(status: string) {
  return e2eRunStatusType(status);
}

function runObject(row: E2ERun) {
  if (row.suite_id == null) return row.scenario_name || "单场景执行";
  return row.suite_name || "套件 #" + row.suite_id;
}

function envName(row: E2ERun) {
  if (row.environment_id == null) return "未记录环境";
  return row.environment_name || "环境 #" + row.environment_id;
}

function formatDuration(ms: number) {
  if (!ms) return "—";
  if (ms < 1000) return `${ms}ms`;
  return `${(ms / 1000).toFixed(1)}s`;
}

function formatTime(value: string | null) {
  if (!value) return "—";
  return formatDateTime(value);
}

function artifactTypeLabel(type: string) {
  const map: Record<string, string> = { SCREENSHOT: "失败截图", TRACE: "操作回放", LOG: "日志", VIDEO: "录屏" };
  return map[type] || "其他证据";
}

function formatBytes(value: number) {
  if (!value) return "0 B";
  if (value < 1024) return `${value} B`;
  return `${(value / 1024).toFixed(1)} KB`;
}

/** projectId 语义：0=全部项目（不传参数）；-1=未归属；正整数=项目 */
function projectParam(): number | undefined {
  return projectId.value === 0 ? undefined : projectId.value ?? undefined;
}

function runParams(): Record<string, unknown> {
  return {
    project_id: projectParam(),
    include_evidence: true,
    keyword: appliedKeyword.value || undefined,
    status: status.value || undefined,
    page: page.value,
    size: size.value,
  };
}

let loadSeq = 0;

function load() {
  return loadRecords(false);
}

function refreshRecords() {
  return loadRecords(true);
}

// 后台刷新只更新当前页，保留搜索、分页与待核对筛选，不重置弹窗中的选项。
async function loadRecords(background: boolean): Promise<void> {
  if (!scopeReady || disposed) return;
  const seq = ++loadSeq;
  if (pollTimer) clearTimeout(pollTimer);
  pollTimer = null;
  if (!background) {
    onlyPending.value = false;
    loading.value = true;
    listError.value = false;
    stats.value = null;
    items.value = [];
    total.value = 0;
  }
  try {
    const runData = await listE2eRuns(runParams(), { silent: background });
    if (seq !== loadSeq) return;
    if (!runData.items.length && page.value > 1) {
      page.value = Math.max(1, Math.ceil(runData.total / size.value));
      updateSearchUrl();
      return void load();
    }
    listError.value = false;
    items.value = runData.items;
    total.value = runData.total;
    if (items.value.some(item => isActive(item.status))) {
      pollTimer = setTimeout(refreshRecords, 2000);
    }
  } catch {
    if (seq === loadSeq) {
      listError.value = true;
      if (background && items.value.some(item => isActive(item.status))) {
        pollTimer = setTimeout(refreshRecords, 5000);
      }
    }
    return;
  } finally {
    if (seq === loadSeq) loading.value = false;
  }
  if (!background || !pollTimer) await loadStats(seq);
}

async function loadStats(seq: number) {
  // 项目复盘统计独立加载：失败不影响列表
  try {
    const data = await e2eRunStats(projectId.value ?? 0);
    if (seq === loadSeq) stats.value = data;
  } catch {
    /* 统计失败不影响列表 */
  }
}

function updateSearchUrl() {
  void router.replace({ query: {
    ...route.query, keyword: appliedKeyword.value || undefined, status: status.value || undefined,
    page: page.value > 1 ? String(page.value) : undefined,
  } });
}

function clearSearch() {
  keyword.value = "";
  status.value = "";
  search();
}

function changePage(value: number) {
  page.value = value;
  updateSearchUrl();
  void load();
}

function search() {
  appliedKeyword.value = keyword.value.trim();
  changePage(1);
}

// 未归属套件和环境仍可能引用有归属的场景。以刚创建的执行快照为准。
watch(() => detail.value?.id, () => {
  const run = detail.value;
  if (!run || recent.value?.id !== run.id || recent.value.project !== undefined) return;
  recent.value.project = run.project_id;
  if (projectId.value === -1 && run.project_id) projectId.value = run.project_id;
});

watch(projectId, scope => {
  if (!scopeReady) return;
  if (createVisible.value) createVisible.value = false;
  if (cronVisible.value) cronVisible.value = false;
  if (scope !== recent.value?.project) recent.value = undefined;
  if (detailVisible.value && scope !== detail.value?.project_id) closeReport();
  page.value = 1;
  load();
});

const preflight = ref<InstanceType<typeof WebRunPreview>>();
const preflightKey = ref<string | null>(null);
const preferredSuite = ref<number>();
const preferredEnvironment = ref<number>();
watch(createVisible, open => {
  if (open) return;
  preflightKey.value = null;
  if (route.query.suite !== undefined && !creating.value && !disposed) {
    const { suite, check_env, check_mode, check_browser, check_stop, ...query } = route.query;
    void router.replace({ query });
  }
});
function chooseTargets(suite?: E2ESuiteChoice, env?: E2ESuiteChoice) {
  selectedSuite.value = suite;
  selectedEnvironment.value = env;
  createForm.suite_id = suite?.id ?? null;
  createForm.environment_id = env?.id ?? null;
}
function reviewScenario(id: number) {
  if (creating.value) return;
  void router.push({ path: "/e2e/scenarios", query: {
    project_id: projectId.value, scenario_id: id, review_suite: createForm.suite_id,
    check_env: createForm.environment_id, check_mode: createForm.execution_mode,
    check_browser: createForm.headless ? undefined : "1",
    check_stop: createForm.continueOnFailure ? undefined : "1",
  } });
}
function openCreate(preselectSuiteId = 0) {
  const returning = preselectSuiteId && route.query.check_env;
  preferredSuite.value = preselectSuiteId || undefined;
  preferredEnvironment.value = returning ? sourceId(route.query.check_env) || undefined : undefined;
  createForm.headless = !(returning && route.query.check_browser === "1");
  createForm.execution_mode = preselectSuiteId && route.query.check_mode !== "smoke" ? "regression" : "smoke";
  createForm.continueOnFailure = !(returning && route.query.check_stop === "1");
  chooseTargets();
  preflightKey.value = null;
  createVisible.value = true;
}

async function create() {
  if (creating.value) return;
  const scope = projectId.value;
  // 产品校验：先确认已选链与环境，再提交（避免把 400 原文丢给用户）
  const suiteId = createForm.suite_id;
  const environmentId = createForm.environment_id;
  if (!suiteId) {
    ElMessage.warning("请选择要执行的业务链");
    return;
  }
  if (!environmentId) {
    ElMessage.warning("请选择执行环境");
    return;
  }
  const key = preflightKey.value;
  if (!key) return;
  creating.value = true;
  try {
    // 以预检时看到的版本提交，服务端在创建前逐项复查，并按原规则持锁争用执行闸。
    const suite = selectedSuite.value;
    const env = selectedEnvironment.value;
    if (!suite || suite.id !== suiteId || !suite.enabled) {
      ElMessage.warning("所选套件已停用或不存在，请重新选择");
      return;
    }
    if (!env || env.id !== environmentId || !env.enabled) {
      ElMessage.warning("所选环境已停用或不存在，请重新选择");
      return;
    }
    const result = await createE2eRun({
      preflight_key: key,
      suite_id: suiteId,
      environment_id: environmentId,
      config: { continue_on_failure: createForm.continueOnFailure, headless: createForm.headless },
      execution_mode: createForm.execution_mode,
    });
    if (disposed || !createVisible.value || scope !== projectId.value) {
      ElMessage.success(`已创建套件执行 #${result.run_id}，可在执行记录查看`);
      return;
    }
    createVisible.value = false;
    followNewRun(result.run_id, suite.project_id ?? env.project_id ?? undefined);
  } catch (err) {
    if (createVisible.value) preflight.value?.invalidate(err);
  } finally {
    creating.value = false;
  }
}

function showReport(id: number, project?: number | null, back?: number) {
  returnRun.value = back;
  onlyFailedSteps.value = false;
  void readReport({ id, project });
  nextTick(() => { if (reportTop.value?.parentElement) reportTop.value.parentElement.scrollTop = 0; });
  if (Number(route.query.id) !== id) {
    // 新报告不能继承旧场景的失败定位，也不能在刷新时再次弹出套件执行框。
    const { suite, scenario_id, step_result, check_env, check_mode, check_browser, check_stop, ...query } = route.query;
    void router.replace({ query: { ...query, id: String(id) } });
  }
}

function reloadReport() {
  if (target.value) void readReport(target.value);
}

function dismissReport() {
  closeReport();
  returnRun.value = undefined;
  if (route.query.id !== undefined) {
    const { id, scenario_id, step_result, ...query } = route.query;
    void router.replace({ query });
  }
}

function viewRelated(id: number, returning = false) {
  const run = detail.value;
  if (returning) showReport(id, target.value?.project);
  else if (run) showReport(id, run.project_id, returnRun.value ?? run.id);
}

function followNewRun(id: number, project?: number | null) {
  if (disposed) return;
  recent.value = { id, project };
  showReport(id, project);
  void refreshRecords();
}

async function cancel(row: E2ERun) {
  if (cancelling.value) return;
  cancelling.value = row.id;
  try {
    await cancelE2eRun(row.id);
    ElMessage.success("取消请求已提交");
    if (target.value?.id === row.id) reloadReport();
    void refreshRecords();
  } catch {
    /* 已由全局拦截器提示 */
  } finally {
    cancelling.value = 0;
  }
}

function retry(row: E2ERun) {
  if (retrying.value || retryVisible.value || isActive(row.status)) return;
  retryRow.value = row;
  retryVisible.value = true;
}

function reviewRetryScenario(id: number) {
  const row = retryRow.value;
  if (!row || retrying.value) return;
  retryVisible.value = false;
  void router.push({ path: "/e2e/scenarios", query: { project_id: row.project_id ?? -1, scenario_id: id } });
}

async function confirmRetry() {
  const row = retryRow.value;
  const key = retryKey.value;
  if (!retryVisible.value || retrying.value || !row || !key) return;
  const previous = target.value;
  const scope = projectId.value;
  retrying.value = row.id;
  try {
    const result = await retryE2eRun(row.id, key, { silent: true });
    if (disposed || scope !== projectId.value) {
      ElMessage.success(`已创建重跑 #${result.run_id}，可在执行记录查看`);
      return;
    }
    retryVisible.value = false;
    if (previous === target.value) followNewRun(result.run_id, row.project_id);
    else {
      recent.value = { id: result.run_id, project: row.project_id };
      void refreshRecords();
    }
  } catch (error) {
    if (retryVisible.value) retryPreview.value?.invalidate(error);
    else if (!disposed) ElMessage.warning("请核对执行记录，确认重跑结果后再操作");
  } finally {
    retrying.value = 0;
  }
}

async function onProjectsReady(list: Project[]) {
  // ProjectFilter 在 ready 后归一化无效的项目参数。保留用户原本指定的范围。
  const requested = route.query.project_id;
  projects.value = list;
  await nextTick();
  if (disposed) return;
  scopeReady = true;
  void load();
  if (requested !== undefined && requested !== String(projectId.value) &&
      (route.query.id !== undefined || route.query.suite !== undefined)) {
    ElMessage.warning("链接指定的项目不可用，请重新选择项目和记录。");
    void router.replace({ query: { project_id: String(projectId.value) } });
    return;
  }
  const suiteId = sourceId(route.query.suite);
  if (route.query.id !== undefined) openDetailFromQuery();
  else if (suiteId) void openCreate(suiteId);
}

watch(() => route.query.id, () => {
  if (scopeReady) openDetailFromQuery();
}, { flush: "post" });

function openDetailFromQuery() {
  const id = sourceId(route.query.id);
  if (route.query.project_id !== undefined && route.query.project_id !== String(projectId.value)) {
    dismissReport();
    return;
  }
  if (id === target.value?.id) return;
  if (!id) {
    closeReport();
    return;
  }
  const scope = projectId.value;
  const row = items.value.find(item => item.id === id);
  showReport(id, row ? row.project_id : scope === -1 ? null : scope || undefined);
}

onUnmounted(() => {
  disposed = true;
  ++loadSeq;
  if (pollTimer) clearTimeout(pollTimer);
  pollTimer = null;
});
</script>

<style scoped>
:global(.web-retry-dialog.el-dialog) {
  max-height: 94vh; max-height: 94dvh; margin-bottom: 0; display: flex; flex-direction: column;
}
:global(.web-retry-dialog .el-dialog__body) { min-height: 0; overflow-y: auto; }
:global(.web-retry-dialog .el-dialog__title) { line-height: 1.35; overflow-wrap: anywhere; }
:global(.web-retry-dialog .el-dialog__footer) { display:flex; align-items:center; justify-content:flex-end; flex-wrap:wrap; row-gap:6px; flex-shrink:0; }
.retry-total { margin-right:auto; font-size:13px; font-weight:600; }
.run-options summary { cursor: pointer; margin: 0 0 14px; color: var(--app-text-secondary); line-height: 1.75; }
.run-progress {
  margin-bottom: 16px;
  padding: 14px 16px;
  background: var(--el-color-primary-light-9);
  border-radius: var(--radius-sm);
  font-variant-numeric: tabular-nums;
}
.run-progress > div:first-child, .report-links {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 4px 16px;
  margin-bottom: 10px;
}
.run-progress strong { color: var(--el-color-primary-dark-2); font-size: 16px; }
.run-progress p { margin: 9px 0 0; font-size: 13px; }
.report-links { justify-content: flex-start; }
.report-links .el-button { margin: 0; min-height: 32px; }

.cleanup-warning { color: var(--el-color-warning-dark-2); }
@media (max-width: 640px) {
  .run-facts :deep(tbody), .run-facts :deep(tr) { display: contents; }
  .run-facts :deep(.el-descriptions__table) {
    display: grid;
    grid-template-columns: 104px minmax(0, 1fr);
  }
  .run-facts :deep(.el-tag) { white-space: normal; height: auto; padding: 3px 5px; line-height: 1.4; }
  .run-facts :deep(.el-descriptions__cell) { overflow-wrap: anywhere; }
}
.step-focus {
  padding: 14px 16px;
  margin-bottom: 16px;
  background: var(--el-color-danger-light-9);
  border-left: 4px solid var(--el-color-danger);
  border-radius: 6px;
  overflow-wrap: anywhere;
}
.step-focus.skipped {
  background: var(--el-color-warning-light-9);
  border-left-color: var(--el-color-warning);
}
.step-actions { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; margin-top: 10px; }
.step-actions .el-button { margin: 0; min-height: 34px; }
.step-actions a, .step-log summary { color: var(--el-color-primary-dark-2); font-size: 14px; cursor: pointer; }
.step-actions a { padding: 6px 2px; }
.step-log { font-size: 13px; white-space: pre-line; overflow-wrap: anywhere; }
.step-focus strong, .step-focus > span { display: block; margin-bottom: 5px; }
.step-neighbors { display: flex; flex-wrap: wrap; column-gap: 20px; font-size: 13px; }
.step-focus p { margin: 8px 0; }
.comparison { color: var(--el-text-color-primary); font-weight: 600; }
:deep(.count-issue td.el-table__cell), :deep(.first-issue td.el-table__cell) { background: var(--el-color-warning-light-9); }
.stats-row {
  display: flex;
  align-items: center;
  gap: 8px;
  background: var(--app-fill, #f5f7fa);
  border: 1px solid var(--app-border, #e4e7ed);
  border-radius: var(--radius-sm, 6px);
  padding: 8px 12px;
  margin-bottom: 12px;
  font-size: 12px;
  color: var(--app-text-secondary);
}
.stats-row b {
  color: var(--app-text-primary);
}
.stats-row .sep {
  color: var(--app-text-secondary);
}
.web-run-row { display:grid; gap:4px; margin-block:4px; word-break:normal; overflow-wrap:anywhere; line-height:1.6; color:var(--app-text-secondary); font-size:13px; }
.web-run-row strong { color:var(--app-text-primary); font-size:15px; }
.run-flags { display:flex; align-items:center; flex-wrap:wrap; gap:4px 10px; }
.web-run-warning { color:var(--el-color-warning-dark-2); }
@media(max-width:900px) {
  .web-runs .toolbar > .el-button { margin-inline-start:0; }
  .web-run-table { border:1px solid var(--app-border); border-radius:var(--radius-lg); }
  .web-run-table :deep(td.el-table__cell) { vertical-align:top; padding-block:10px; }
  .web-run-table :deep(td:first-child .cell) { padding-top:6px; text-align:center; }
  .web-run-table .el-button { min-height:36px; font-size:14px; }
}
</style>
