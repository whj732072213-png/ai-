<template>
  <div class="page">
    <ReviewReturn v-if="!detailVisible" />
    <FailureTriage v-if="detail && detailVisible && !detailLoading && !detailError" ref="triage"
      kind="api" :run-id="detail.execution.id" :project="detail.execution.project_id" />
    <section ref="setupPanel" class="execution-setup" aria-label="执行配置">
      <div class="setup-heading">
        <div><h2>执行配置</h2><p class="muted project-context" :title="selectedProjectName">{{ selectedProjectName }}</p></div>
        <nav v-if="projectId !== null" class="quick-links" aria-label="接口准备">
          <router-link v-if="!candidatePlan" class="quick-link" :to="{ path: '/testcases', query: { project_id: String(projectId ?? 0), case_type: 'api', status: 'approved', return_to: route.fullPath, ...(typeof route.query.selection_ref === 'string' ? { selection_ref: route.query.selection_ref } : {}) } }"><ListChecks :size="16" aria-hidden="true" />选择或审核接口用例</router-link>
          <router-link class="quick-link" :to="{ path: '/environments', query: { project_id: String(projectId ?? 0), return_to: route.fullPath } }"><Settings2 :size="16" aria-hidden="true" />配置接口环境</router-link>
        </nav>
      </div>
      <div class="execution-fields">
        <label class="execution-field"><span>项目范围</span><ProjectFilter v-model="projectId" :default-scope="route.query.id ? 'all' : 'first'" @ready="(list) => (projects = list)" /></label>
        <template v-if="projectId !== null">
          <div class="execution-field">
            <span>执行环境 <span class="muted">· 必选</span></span>
            <ApiEnvironmentSelect :key="projectId" :model-value="requestedEnvironment" :project="projectId"
              :disabled="running || !!candidatePlan" guide @resolved="selectedEnvironment = $event"
              @update:model-value="persistEnvironment" />
          </div>
          <label class="execution-field"><span>用例优先级 <span class="muted">· 可选</span></span>
            <el-select v-model="levels" aria-label="用例优先级" :disabled="running || hasExplicitSelection" placeholder="全部优先级" multiple collapse-tags collapse-tags-tooltip clearable @change="persistLevels">
              <el-option v-for="level in ['P0', 'P1', 'P2', 'P3']" :key="level" :label="level" :value="level" />
            </el-select>
          </label>
          <div class="execution-actions">
            <el-button v-if="!candidatePlan" :disabled="running || !projectId || projectId === 0" @click="openPicker">选择接口用例</el-button>
            <el-button type="primary" :icon="Play" :loading="running" :disabled="arranging || !environmentId || !!selectionState.error || !!sequenceError || (!!candidatePlan && !observedBuild)" @click="run">开始执行</el-button>
          </div>
        </template>
      </div>
      <template v-if="projectId !== null">
        <div class="scope-summary" aria-label="接口执行范围">
          <el-tag v-if="hasExplicitSelection && selectionState.record" effect="light">精确选择 {{ selectionState.record.caseIds.length }} 条</el-tag>
          <span v-else-if="!hasExplicitSelection">范围：所选环境同项目的已通过接口用例</span>
          <el-button v-if="hasExplicitSelection" :disabled="running" size="small" @click="clearSelection">{{ candidatePlan ? "退出清单，改按项目执行" : "清除精确选择，改按项目执行" }}</el-button>
          <ApiCombinations v-if="projectId && !candidatePlan" :project="projectId"
            :created="projects.find(p => p.id === projectId)?.created_at || ''"
            :disabled="running || (!!requestedEnvironment && !environmentId)" :invalid="sequenceError || selectionState.error"
            :target="selectedEnvironment" :environment="environmentId" :ids="selectionIds" :mode="executionMode" @apply="applyCombination" />
          <el-tag v-if="executionMode === 'sequence' && orderedIds.length" type="info">{{ orderedIds.length }} 步（含重复）</el-tag>
          <router-link class="asset-link" v-if="selectionState.record && positiveInt(route.query.retry_of, 0)"
            :to="{path:'/executions',query:{ ...route.query,id:route.query.retry_of }}">复测来源 #{{ route.query.retry_of }}</router-link>
          <details v-if="selectionState.record" class="selection-ids"><summary>查看用例 ID · 刷新后重新预演</summary><p>{{ selectionState.record.caseIds.join("、") }}</p></details>
        </div>
        <div v-if="candidatePlan" class="candidate-scope" role="group" aria-label="核实本次部署">
          <strong>版本核验 · {{ candidatePlan.build }} · 清单 {{ candidatePlan.plan_id.slice(0, 8) }}</strong>
          <label>当前实际构建号
            <el-input v-model.trim="observedBuild" :disabled="running" maxlength="120" placeholder="请查部署记录后填写" />
          </label>
          <router-link v-if="!route.query.delivery" class="quick-link" :to="{path:'/reports', query:{project_id:candidatePlan.project_id}}">返回报告核对证据</router-link>
          <small v-if="candidatePlan.probe_case_id">每步前后用 #{{ candidatePlan.probe_case_id }} 回查版本，补跑也会回查。读取失败或发现换版会停止后续请求。</small>
          <small>人工填报，仅用于本次执行。无法确认时请勿提交。</small>
        </div>
        <div class="sequence-config">
          <span>执行方式 </span><el-radio-group aria-label="接口执行方式" :model-value="executionMode" :disabled="running || arranging" @update:model-value="setExecutionMode"><el-radio-button value="independent">独立用例</el-radio-button><el-radio-button value="sequence">顺序业务链</el-radio-button></el-radio-group>
          <template v-if="executionMode==='sequence'">
            <p class="muted">按下方顺序发送，响应变量传给后续步骤；前置失败时阻断剩余请求。UUID、随机字符串等在用例详情配置。目标已写入的数据不会因失败或取消自动回滚，可将删除资源作为末尾步骤。</p>
            <el-alert v-if="sequenceError" :title="sequenceError" type="error" :closable="false" />
            <el-button v-if="sequenceError && selectionState.record && route.query.order !== undefined" size="small" :disabled="running" @click="resetOrder">
              恢复初始顺序
            </el-button>
            <ApiSequenceSteps v-if="!sequenceError" ref="stepEditor" :rows="sequenceFlow" :disabled="running || arranging"
              :frozen="!!candidatePlan" :resettable="!!route.query.order && orderedIds.join(',')!==initialOrder.join(',')"
              :undoable="!!previousSteps" @change="changeSteps" @reset="resetOrder" @open="openSequenceCase" @undo="undoSteps" />
          </template>
        </div>
        <details class="execution-help"><summary>执行规则与后台运行说明</summary>
          <p>精确选择最多200条，任何不可执行成员都会整批阻断；按项目执行时会排除失效或冲突用例。确认前预演实际范围，提交后输入变化会阻止受影响请求；已发送请求不能撤回。</p>
          <p>任务完成不等于用例全部通过。执行在后台进行（最长约2小时，用例多时自动放宽），本页自动轮询进度。</p>
        </details>
      </template>
    </section>
    <section v-if="assertionIssues.length" ref="issuePanel" tabindex="-1" class="assertion-issues" aria-label="断言配置需修正">
      <h3>请先修正 {{ assertionIssues.length }} 条用例的断言</h3>
      <p>本次没有发出业务请求。请核对原预期，修改后重新审核，再返回原范围预演。</p>
      <ApiAssertionIssues :issues="assertionIssues" :sequence="executionMode === 'sequence'" :target="assertionTarget" />
    </section>
    <el-alert v-if="selectionState.error" :title="selectionState.error" type="error" :closable="false" show-icon />
    <el-alert v-if="selectionPolicyError" :title="selectionPolicyError" type="error" :closable="false" show-icon />

    <el-alert v-if="previousRun" type="info" show-icon @close="previousRun=null"
      :title="'原项目已提交执行 #'+previousRun.id+'，请回原项目查看结果'">
      <a class="asset-link" :href="router.resolve({path:'/executions',query:{project_id:previousRun.project,id:previousRun.id}}).href"
        target="_blank" rel="noopener">在新标签页查看原执行</a>
    </el-alert>

    <el-progress
      v-if="running && execProgress.total > 0"
      :percentage="execProgress.percent"
      :stroke-width="10"
      style="margin-bottom: 12px"
    >
      <template #default>
        <span class="muted">执行中：{{ execProgress.done }}/{{ execProgress.total }} 条用例已出结果</span>
      </template>
    </el-progress>

    <el-alert v-if="runResult" class="run-notification" :title="runResult" :description="runWarning" :type="runResultType" show-icon :closable="true" style="margin-bottom: 12px" />

    <section v-if="projectId !== null" class="execution-history" aria-label="执行记录">
      <div class="history-heading">
        <h2>执行记录 <span class="muted">{{ total }} 次</span></h2>
        <div class="history-tools">
          <el-input v-model="keyword" aria-label="搜索执行记录" placeholder="搜索执行名称或失败摘要" clearable @keyup.enter="searchExecutions" @clear="searchExecutions" />
          <el-button :icon="Search" @click="searchExecutions">搜索</el-button>
          <el-button :icon="RefreshCw" :loading="loading" @click="load">刷新</el-button>
          <el-button :loading="exporting" title="导出范围由现有导出接口决定，不等于上方精确选择；导出已通过接口用例" @click="exportScripts">导出 pytest 脚本</el-button>
        </div>
      </div>
    <div v-if="narrow && executions.length" class="history-list" v-loading="loading">
      <article v-for="row in executions" :key="row.id">
        <div class="result-heading">
          <strong>#{{ row.id }}</strong>
          <el-tag size="small" :type="executionTone(row)">{{ executionLabel(row) }}</el-tag>
          <el-button v-if="row.status === 'running'" link type="danger" @click="cancelExecutionRow(row)">取消</el-button>
          <el-button link type="primary" @click="openDetail(row)">详情</el-button>
        </div>
        <div class="run-name">{{ row.name }}</div>
        <div class="run-metadata">
          <span v-if="projectId === 0">{{ row.project_name || "未归属" }}{{ row.project_status === "archived" ? "（已归档）" : "" }}</span>
          <span>{{ row.environment_name || "未记录环境" }}</span><span>{{ row.execution_mode==='sequence'?'顺序业务链':'独立用例' }}</span>
          <time>{{ formatDateTime(row.started_at) }}</time>
        </div>
        <div class="case-counts"><span>{{ row.passed }} 通过</span><span :class="{ 'failed-count': row.failed > 0 }">{{ row.failed }} 失败</span><span class="muted">共 {{ row.total }}</span></div>
      </article>
    </div>
    <el-table v-else :data="executions" v-loading="loading" size="small" max-height="560">
      <el-table-column label="执行名称" min-width="200" show-overflow-tooltip>
        <template #default="{ row }"><span class="muted">#{{ row.id }}</span> {{ row.name }}</template>
      </el-table-column>
      <el-table-column prop="environment_name" label="环境" min-width="160" show-overflow-tooltip />
      <el-table-column v-if="projectId === 0" label="所属项目" min-width="200" show-overflow-tooltip>
        <template #default="{ row }">
          <el-tag v-if="row.project_id" class="project-tag" size="small" :type="row.project_status === 'archived' ? 'info' : ''">
            {{ row.project_name }}<template v-if="row.project_status === 'archived'">（已归档）</template>
          </el-tag>
          <span v-else class="muted">未归属</span>
        </template>
      </el-table-column>
      <el-table-column label="方式" width="100"><template #default="{row}">{{ row.execution_mode==='sequence'?'顺序业务链':'独立用例' }}</template></el-table-column>
      <el-table-column label="任务状态" width="156">
        <template #default="{ row }">
          <el-tag size="small" :type="executionTone(row)">{{ executionLabel(row) }}</el-tag>
        </template>
      </el-table-column>
      <el-table-column label="用例结果" min-width="170">
        <template #default="{ row }"><span class="case-counts"><span>{{ row.passed }} 通过</span><span :class="{ 'failed-count': row.failed > 0 }">{{ row.failed }} 失败</span><span class="muted">共 {{ row.total }}</span></span></template>
      </el-table-column>
      <el-table-column label="开始时间" width="180">
          <template #default="{ row }">{{ formatDateTime(row.started_at) }}</template>
        </el-table-column>
      <el-table-column label="操作" width="110" fixed="right">
        <template #default="{ row }">
          <el-button link type="primary" @click="openDetail(row)">详情</el-button>
          <el-button v-if="row.status === 'running'" link type="danger" @click="cancelExecutionRow(row)">取消</el-button>
        </template>
      </el-table-column>
        <template #empty>
          <div v-if="loadError && !loading" role="alert"><p>执行记录加载失败，请重试</p><el-button @click="load">重试加载记录</el-button></div>
          <el-empty v-else-if="!loading && executions.length === 0" :description="keyword.trim() ? '没有匹配的执行记录，可清空搜索后重试' : '当前项目还没有执行记录，准备好用例和环境即可开始'" :image-size="70">
            <router-link class="quick-link" :to="{path:'/testcases',query:{project_id:String(projectId ?? 0),case_type:'api',status:'approved'}}">准备已通过接口用例</router-link>
          </el-empty>
        </template>
    </el-table>
    <el-pagination
      v-if="total > 0"
      v-model:current-page="page"
      :page-size="pageSize"
      :total="total"
      aria-label="执行记录分页"
      :layout="narrow ? 'prev, pager, next, slot' : 'total, slot, prev, pager, next'"
      :pager-count="5"
      style="margin-top: 12px; justify-content: flex-end"
      @current-change="changePage"
    >
      <PageSizeChoice label="执行记录每页条数" :value="pageSize" @change="onSizeChange" />
    </el-pagination>

    </section>

    <el-drawer v-model="detailVisible" class="run-detail-drawer" :title="`执行详情 · #${current?.id || ''}`" size="min(960px, 100vw)">
      <template #header="{ titleId }">
        <div class="run-title">
          <h2 :id="titleId">执行详情 <span>#{{ current?.id }}</span></h2>
          <el-tag v-if="detail" size="small" :type="executionTone(detail.execution)">{{ executionLabel(detail.execution) }}</el-tag>
        </div>
      </template>
      <ReviewReturn />
      <div v-if="detailLoading && !detail" class="detail-loading" v-loading="true" aria-label="正在加载执行详情" />
      <el-alert v-if="detailError" :title="detailError" type="error" :closable="false" show-icon>
        <el-button @click="retryDetail">重试加载详情</el-button>
      </el-alert>
      <div v-if="detail" ref="runPanel" class="run-panel" v-loading="detailLoading" :aria-busy="detailLoading">
        <section v-if="detail.execution.status==='running'" class="detail-follow" aria-label="接口执行跟踪">
          <span role="status" v-if="readFailures>=3">连接中断，已保留上次结果。任务可能仍在执行。</span>
          <span role="status" v-else-if="readFailures">暂时无法更新，正在重试。已显示上次结果。</span>
          <span v-else>自动更新进度。关闭详情不会取消执行。</span>
          <el-button v-if="readFailures>=3" plain size="small" @click="reconnectDetail">重新连接</el-button>
        </section>
        <div class="run-overview">
          <div class="run-stats">
            <span>用例 <b>{{ detail.execution.total }}</b></span>
            <span>通过 <b>{{ detail.execution.passed }}</b></span>
            <span :class="{ 'has-failures': detail.execution.failed > 0 }">失败 <b>{{ detail.execution.failed }}</b></span>
          </div>
          <details class="run-info">
            <summary>{{ detail.execution.execution_mode === 'sequence' ? '顺序业务链' : '独立用例' }} · 执行信息</summary>
            <div v-if="detail.execution.execution_mode === 'sequence'">前置步骤失败会阻断后续请求。</div>
            <div v-if="detail.execution.allure_dir">本地查看 Allure 报告 <code>allure serve {{ detail.execution.allure_dir }}</code></div>
            <div v-else>本次未记录 Allure 报告目录。</div>
          </details>
        </div>
        <ApiExecutionReview v-if="detail.execution.status !== 'running'" :id="detail.execution.id"
          :project="detail.execution.project_id" :mode="detail.execution.execution_mode"
          :failed="!!detail.execution.failed || !!detail.first_failure" :running="running"
          @retry="prepareRetry" @locate="locateCompared" />
        <p v-if="detail.execution.candidate" class="run-notice">
          版本清单 {{ detail.execution.candidate.plan_id.slice(0, 8) }} · 人工填报 {{ detail.execution.candidate.build }} ·
          {{ new Date(detail.execution.candidate.observed_at + "Z").toLocaleString("zh-CN", { hour12: false }) }}
        </p>
        <p v-if="detail.execution.skipped_stale || detail.execution.skipped_conflict" class="run-notice">
          已跳过 {{ detail.execution.skipped_stale ?? 0 }} 条失效用例、{{ detail.execution.skipped_conflict ?? 0 }} 条冲突用例。
        </p>
        <el-alert v-if="detail.execution.error_summary"
          :title="`${detail.execution.error_code || '错误'}${detail.execution.return_code != null ? `（退出码 ${detail.execution.return_code}）` : ''}`"
          :description="detail.execution.error_summary" type="error" :closable="false" show-icon />
        <el-alert v-if="detail.execution.outcome_warning && !detail.first_failure" class="outcome-warning" title="业务结果证据不足"
          :description="detail.execution.outcome_warning" type="warning" show-icon :closable="false" />

        <section v-if="detail.first_failure && !firstInView" class="diagnostic-summary" aria-label="本次执行首个失败或错误">
          <div class="summary-heading">
            <CircleAlert :size="19" aria-hidden="true" />
            <div>
              <strong>首个失败<template v-if="firstDiagnostics?.step"> · 第 {{ firstDiagnostics.step }} 步</template></strong>
              <div v-if="firstDiagnostics" class="run-metadata">
                <span v-if="firstDiagnostics.http_status">HTTP {{ firstDiagnostics.http_status }}</span>
                <span>{{ firstDiagnostics.failed_total }} 项断言未通过</span>
              </div>
            </div>
            <el-button v-if="detail.first_failure.result_id" link type="primary" @click="triage?.open(detail.first_failure.result_id)">排查首败</el-button>
            <el-button :icon="Crosshair" type="primary" plain @click="locateFirstFailure">定位失败行</el-button>
          </div>
          <AssertionComparison v-if="firstDiagnostics?.items.length" :diagnostics="firstDiagnostics" />
          <p v-else class="historical-hint">本次记录未保存结构化断言预期，当前用例的预期不适用于这次历史记录。</p>
        </section>
        <p v-if="detail.execution.outcome_warning && detail.first_failure" class="evidence-notice">
          <CircleAlert :size="15" aria-hidden="true" /><span><strong>业务结果证据不足</strong>　{{ detail.execution.outcome_warning }}</span>
        </p>
        <div class="result-toolbar">
          <h2>执行结果 <span class="muted">{{ detailTotal }} 条</span></h2>
          <el-button v-if="route.query.result_id && !detailLoading && String(locatedId)!==route.query.result_id"
            size="small" type="primary" plain @click="retryDetail">回到指定结果</el-button>
          <el-select v-model="detailStatus" aria-label="结果筛选" placeholder="全部结果" clearable @change="onDetailStatusChange">
            <el-option label="通过" value="passed" />
            <el-option label="失败" value="failed" />
            <el-option label="错误" value="error" />
            <el-option label="跳过" value="skipped" />
          </el-select>
        </div>
        <div class="snapshot-note"><ShieldCheck :size="15" aria-hidden="true" />快照已脱敏，仅反映本次执行。当前用例可能已更新。</div>
        <div class="result-list">
          <article v-for="(row,position) in detailResults" :key="detailRowKey(row)" :data-result-id="row.result_id || undefined"
            tabindex="-1" class="result-card" :class="{ 'located-result':row.result_id && row.result_id === locatedId, 'first-failure': row.result_id && row.result_id === detail.first_failure?.result_id }">
            <div class="result-heading">
              <span v-if="row.result_id && row.result_id === detail.first_failure?.result_id" class="first-label">
                <CircleAlert :size="15" aria-hidden="true" />{{ row.status === 'error' ? '首个错误' : '首个失败' }}
              </span>
              <el-tag v-else size="small" :type="resultStatusType(row.status)">{{ resultStatusLabel(row.status) }}</el-tag>
              <strong v-if="row.diagnostics?.step">第 {{ row.diagnostics.step }} 步</strong>
              <strong v-else-if="sequenceStep(row,position)">第 {{ sequenceStep(row,position) }} 步</strong>
              <span v-if="row.result_id" :class="row.result_id===locatedId?'located-number':'muted'">
                {{ row.result_id===locatedId?'已定位 · ':'' }}结果 {{ row.result_id }}
              </span>
              <router-link v-if="row.case_id" class="asset-link" :aria-label="`查看当前用例 #${row.case_id}`"
                :to="{path:'/testcases',query:{project_id:String(detail.execution.project_id ?? -1),case_type:'api',status:'all',case_id:String(row.case_id),return_to:route.fullPath}}">
                用例 #{{ row.case_id }}
              </router-link>
              <span v-else>无关联用例</span>
              <div class="run-metadata">
                <span v-if="row.diagnostics?.http_status">HTTP {{ row.diagnostics.http_status }}</span>
                <span v-if="row.level">{{ row.level }}</span>
                <span>{{ row.duration_ms }} ms</span>
              </div>
              <el-button v-if="row.result_id && ['failed','error'].includes(row.status) && detail.execution.status!=='running'" link
                type="primary" @click="triage?.open(row.result_id)">排查失败</el-button>
              <el-button link type="primary" :icon="Braces" @click="showSnapshot(row)">请求 / 响应</el-button>
            </div>
            <AssertionComparison v-if="row.diagnostics?.items.length" :diagnostics="row.diagnostics" />
            <details v-if="row.error_message && row.diagnostics?.items.length" class="raw-error">
              <summary>查看原始报错</summary>
              <div>{{ row.error_message }}</div>
            </details>
            <div v-else-if="row.error_message" class="row-error">{{ row.error_message }}</div>
            <p v-if="!row.diagnostics?.items.length && row.status === 'failed' && (firstInView || row.result_id !== detail.first_failure?.result_id)" class="historical-hint">历史未记录结构化预期</p>
          </article>
          <div v-if="!detailResults.length" class="empty-results" role="status">
            {{ detailStatus ? "没有符合筛选条件的结果" : "本次执行暂无用例结果" }}
            <el-button v-if="detailStatus" link type="primary" @click="detailStatus = ''; onDetailStatusChange()">查看全部</el-button>
          </div>
        </div>
        <el-pagination
          v-if="detailTotal > detailPageSize" :current-page="detailPage" :page-size="detailPageSize"
          :total="detailTotal" layout="prev, pager, next" size="small" :pager-count="5"
          @update:current-page="changeDetailPage" />
      </div>
    </el-drawer>

    <ApiChoiceDialog v-if="pickerVisible && projectId" :project="projectId" :ids="selectionState.record?.caseIds || []"
      @close="pickerVisible = false" @apply="confirmPicker" />

    <el-dialog v-model="snapshotVisible" :title="snapshotRow?.case_id ? `请求/响应快照 · 用例 #${snapshotRow.case_id}` : '请求/响应快照'" width="min(720px, 94vw)" top="5vh">
      <p class="snapshot-note">仅显示当时记录的脱敏数据，当前用例的版本和验证结果可能不同。</p>
      <h4>请求</h4>
      <pre class="json">{{ JSON.stringify(snapshotRow?.request_snapshot || {}, null, 2) }}</pre>
      <h4>响应</h4>
      <pre class="json">{{ JSON.stringify(snapshotRow?.response_snapshot || {}, null, 2) }}</pre>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { ListChecks, Settings2, Play, Search, RefreshCw, CircleAlert, Crosshair, Braces, ShieldCheck } from "lucide-vue-next";
import { ElMessage, ElMessageBox } from "element-plus";
import { computed, h, nextTick, onMounted, onUnmounted, ref, shallowRef, watch } from "vue";
import ApiExecutionScope from "@/components/ApiExecutionScope.vue";
import { useRoute, useRouter } from "vue-router";

import type { CandidatePlan } from "@/api/reports";
import { apiExecutionReturnTarget, readCandidate, readApiSelection, saveApiSelection, type ApiSelectionResult } from "@/utils/apiSelection";
import ApiChoiceDialog from "@/components/ApiChoiceDialog.vue";
import ApiCombinations from "@/components/ApiCombinations.vue";
import ApiSequenceSteps from "@/components/ApiSequenceSteps.vue";
import ApiExecutionReview from "@/components/ApiExecutionReview.vue";
import ReviewReturn from "@/components/ReviewReturn.vue";
import FailureTriage from "@/components/FailureTriage.vue";
import { type ExecutionPosition, positionMatches } from "@/utils/coverageWork";
import { resultPosition, executionChoices, type ExecutionChoice, type ExecutionReview } from "@/api/executionReview";
import { editSequence, reconcileOrder, variableFlow, type ApiCombination, type RunMode, type SequenceEdit } from "@/utils/apiCombinations";
import { formatDateTime } from "@/utils/datetime";
import { executionStatusLabel, executionStatusType } from "@/utils/labels";
import type { EnvironmentRow } from "@/api/environments";
import ApiAssertionIssues, { type AssertionIssue } from "@/components/ApiAssertionIssues.vue";
import ApiEnvironmentSelect from "@/components/ApiEnvironmentSelect.vue";
import { type Project } from "@/api/projects";
import ProjectFilter from "@/components/ProjectFilter.vue";
import PageSizeChoice from "@/components/PageSizeChoice.vue";
import AssertionComparison from "@/components/AssertionComparison.vue";
import { useNarrowLayout } from "@/composables/useNarrowLayout";
import {
  cancelExecution,
  createExecution,
  previewExecution,
  exportPytestScript,
  getExecution,
  listExecutions,
  type ExecutionDetail,
  type AssertionDiagnostics,
  type ExecutionResult,
  type ExecutionSummary,
} from "@/api/executions";

const narrow = useNarrowLayout();
const selectedEnvironment = shallowRef<EnvironmentRow>();
const projects = ref<Project[]>([]);
const projectId = ref<number | null>(null);

const route = useRoute();
const router = useRouter();
const keyword = ref(typeof route.query.keyword === "string" ? route.query.keyword.slice(0, 200) : "");
const positiveInt = (value: unknown, fallback: number) => /^\d+$/.test(String(value)) && Number.isSafeInteger(Number(value)) && Number(value) > 0 ? Number(value) : fallback;
const selectedProjectName = computed(() => projectId.value === null ? "确认项目范围后可查看记录和执行用例" : projects.value.find(p => p.id === projectId.value)?.name || (projectId.value === -1 ? "未归属项目" : "全部项目"));
const requestedEnvironment = computed(() => positiveInt(route.query.environment_id, 0) || null);
const environmentId = computed(() => {
  const item = selectedEnvironment.value;
  if (!item || item.id !== requestedEnvironment.value || projectId.value === null) return null;
  return projectId.value === 0 || (item.project_id ?? -1) === projectId.value ? item.id : null;
});
function persistEnvironment(id: number | null) {
  void router.replace({query: { ...route.query, environment_id:id || undefined }});
}
function persistLevels() {
  const query = {...route.query};
  if (levels.value.length) query.levels = levels.value.join(","); else delete query.levels;
  void router.replace({query});
}
async function persistList() {
  const query = {...route.query, page: String(page.value), size: String(pageSize.value), keyword: keyword.value.trim().slice(0, 200)};
  await router.replace({query});
}
async function changePage() { await persistList(); await load(); }

const loadError = ref("");
const selectionPolicyError = ref("");
const selectionState = shallowRef<ApiSelectionResult>({record:null,error:""});
const executionMode=computed(() => route.query.mode==='sequence'?'sequence':'independent');
const sequenceChoices = ref<ExecutionChoice[]>([]);
let sequenceNameSeq = 0;
const sequenceFlow = computed(() => variableFlow(orderedIds.value, sequenceChoices.value));
const initialOrder = computed(() => selectionState.value.record?.initialOrder || selectionState.value.record?.caseIds || []);
const orderedIds = computed(() => typeof route.query.order === "string" ? route.query.order.split(",").map(Number) : initialOrder.value);
const sequenceError=computed(() => {
  if(executionMode.value!=='sequence') return '';
  const ids=orderedIds.value;const selected=selectionState.value.record?.caseIds || [];
  if(route.query.order !== undefined && (typeof route.query.order !== "string" || !/^[1-9]\d*(,[1-9]\d*)*$/.test(route.query.order)))
    return "步骤顺序格式无效，请恢复初始顺序。";
  if(!selected.length) return '请先明确选择同项目接口用例，再安排执行顺序。';
  if(ids.length>200 || !ids.length || ids.some(id=>!Number.isSafeInteger(id) || id<=0) || JSON.stringify([...new Set(ids)].sort((a,b)=>a-b))!==JSON.stringify(selected)) return '步骤顺序与当前选例不一致，请恢复初始顺序后重新编排。';
  return '';
});
function setExecutionMode(value:unknown) {const query={...route.query,mode:String(value)};void router.replace({query});}
const stepEditor = ref<InstanceType<typeof ApiSequenceSteps>>();
const arranging = ref(false);
type PriorSteps = {reference:string; original:string; order:string|undefined; ids:number[]; retry:string|undefined; focus:number};
const previousSteps = shallowRef<PriorSteps|null>(null);

// 同一标签页中，选例可能在编排、预演或确认期间过期。禁止用页面中的旧内容补建选择。
function confirmSelectionSource() {
  if (!hasExplicitSelection.value) return true;
  const {record,error}=readApiSelection(route.query.selection_ref,projectId.value);
  const plan=candidatePlan.value;
  if (record && JSON.stringify(record)===JSON.stringify(selectionState.value.record) &&
      record.planId===plan?.plan_id && (!plan || JSON.stringify(readCandidate(record.projectId))===JSON.stringify(plan))) return true;
  previousSteps.value=null;
  selectionState.value={record:null,error:error || (plan
    ? "清单已失效或发生变化，请从版本核验重新发起。当前不会按项目执行。"
    : "选例已变化，请重新选择并预演。当前不会按项目执行。")};
  observedBuild.value="";
  candidatePlan.value=null;
  ElMessage.warning("选例已变化或过期，请重新选择并预演");
  return false;
}

async function changeSteps(edit:SequenceEdit) {
  const project=projectId.value, reference=route.query.selection_ref;
  if (arranging.value || running.value || !project || typeof reference!=="string" || sequenceError.value) return;
  if (!confirmSelectionSource()) return;
  const next=editSequence(orderedIds.value,edit,!!candidatePlan.value);
  if (!next) {
    void stepEditor.value?.focusStep(edit.index,"顺序没有变化");
    return;
  }
  const before:PriorSteps={
    reference, original:JSON.stringify(selectionState.value.record), order:typeof route.query.order==="string"?route.query.order:undefined, ids:[...orderedIds.value],
    retry:typeof route.query.retry_of==="string"?route.query.retry_of:undefined, focus:edit.index,
  };
  const id=before.ids[edit.index];
  const removedCase=edit.kind==="remove" && !next.ids.includes(id);
  const order=next.ids.join(",");
  arranging.value=true;
  try {
    // 移除最后一次出现的用例必须缩小明确选例，不能从当前项目补入其它用例。
    const refId=removedCase ? saveApiSelection(project,next.ids,undefined,true) : reference;
    await router.replace({query:{...route.query,order,selection_ref:refId,retry_of:removedCase?undefined:before.retry}});
    if (disposed || route.query.selection_ref!==refId || route.query.order!==order ||
        projectId.value!==project || running.value || sequenceError.value) return;
    previousSteps.value=before;
    const note = edit.kind==="remove" ? "已移除第 "+(edit.index+1)+" 步 · 用例 #"+id :
      "用例 #"+id+(edit.kind==="repeat"?" 已重复到第 ":" 已移至第 ")+(next.index+1)+" 步";
    await stepEditor.value?.focusStep(next.index,note);
  } catch {
    ElMessage.error("未能保存顺序，请检查标签页存储并核对当前选例。");
  } finally { arranging.value=false; }
}

async function undoSteps() {
  const prior=previousSteps.value;
  if (!prior || arranging.value || running.value || !projectId.value || sequenceError.value) return;
  if (!confirmSelectionSource()) return;
  const {record}=readApiSelection(prior.reference,projectId.value);
  if (!record || JSON.stringify(record)!==prior.original) {
    previousSteps.value=null;
    ElMessage.warning("原选择已失效，当前顺序未改变。请重新核对用例。");
    return;
  }
  arranging.value=true;
  try {
    await router.replace({query:{...route.query,selection_ref:prior.reference,order:prior.order,retry_of:prior.retry}});
    if (disposed || route.query.selection_ref!==prior.reference || orderedIds.value.join(",")!==prior.ids.join(",")) return;
    previousSteps.value=null;
    await stepEditor.value?.focusStep(prior.focus,"已撤销上一步，恢复原有 "+prior.ids.length+" 步");
  } finally { arranging.value=false; }
}
function resetOrder() {
  if (running.value || arranging.value || !confirmSelectionSource()) return;
  const query={...route.query};
  delete query.order;
  void router.replace({query});
}
function openSequenceCase(id:number) {void router.push({path:'/testcases',query:{project_id:String(projectId.value ?? 0),case_type:'api',status:'all',case_id:String(id),return_to:route.fullPath}});}
// 只在选例来源变化时读取。调整顺序、展开详情、翻页都不应清空行高和变量提示。
watch(() => {
  const record = selectionState.value.record;
  return record ? JSON.stringify([record.projectId,record.createdAt,record.caseIds]) : "";
}, async () => {
  const seq = ++sequenceNameSeq;
  sequenceChoices.value = [];
  const record = selectionState.value.record;
  if (!record) return;
  try {
    const result = await executionChoices(record.projectId, {ids:record.caseIds});
    if (!disposed && seq === sequenceNameSeq) sequenceChoices.value = result.items;
  } catch { /* 显示编号，实际依赖和执行范围由后端在预演时核对。 */ }
});
const candidatePlan = shallowRef<CandidatePlan | null>(null);
const observedBuild = ref("");
const hasExplicitSelection = computed(() => ["selection_ref","candidate","retry_of","order"].some(key => route.query[key] !== undefined));
function restoreSelection() {
  selectionState.value = hasExplicitSelection.value ? readApiSelection(route.query.selection_ref, projectId.value) : {record:null,error:""};
  const record = selectionState.value.record;
  const plan = record?.planId ? readCandidate(record.projectId) : null;
  if (candidatePlan.value?.plan_id !== plan?.plan_id) observedBuild.value = "";
  candidatePlan.value = null;
  if (record?.planId || route.query.candidate !== undefined) {
    if (!plan || !record || plan.plan_id !== record.planId || !record.caseIds.every(id => plan.case_ids.includes(id))) {
      selectionState.value = { record: null, error: "清单已失效或发生变化，请从版本核验重新发起。当前不会按项目执行。" };
    } else candidatePlan.value = plan;
  }
  selectionPolicyError.value = "";
  if (hasExplicitSelection.value) levels.value = [];
}
async function clearSelection() {
  const query = {...route.query}; delete query.selection_ref; delete query.candidate; delete query.order; delete query.mode; delete query.retry_of;
  await router.replace({query}); restoreSelection();
}
const pickerVisible = ref(false);
function openPicker() {
  if (candidatePlan.value || running.value || !projectId.value) return;
  restoreSelection();
  pickerVisible.value = true;
}
async function confirmPicker(ids: number[]) {
  const selected = executionMode.value === "sequence" && !sequenceError.value
    ? reconcileOrder(orderedIds.value, ids) : ids;
  await applySelection(projectId.value!, selected, executionMode.value, environmentId.value);
}
async function applyCombination(combo: ApiCombination) {
  if (combo.project !== projectId.value || candidatePlan.value) return;
  await applySelection(combo.project, combo.ids, combo.mode, combo.environment);
}
async function prepareRetry(record: ExecutionReview) {
  const scope = record.project_id ?? -1;
  if (running.value || record.id !== current.value?.id || !record.environment_id ||
      record.blocked.length || !record.retry_ids.length || !detailVisible.value) return;
  if (scope > 0 && !projects.value.some(p => p.id === scope)) {
    ElMessage.warning("原项目不可用，请核对后再复测");
    return;
  }
  if (record.plan_id) {
    const plan = readCandidate(scope);
    if (!plan || plan.plan_id !== record.plan_id || plan.environment_id !== record.environment_id ||
        !record.retry_ids.every(id => plan.case_ids.includes(id))) {
      ElMessage.warning("原清单已失效，请回报告重新核对");
      return;
    }
  }
  await applySelection(scope, record.retry_ids, record.mode, record.environment_id, record.plan_id, record.id);
}
async function applySelection(project: number, ids: number[], mode: RunMode, environment: number|null,
                              planId?: string|null, original?: number) {
  if (running.value || !project) return;
  try {
    const reference = saveApiSelection(project, ids, planId ?? undefined, mode === "sequence");
    const query = {
      ...route.query, project_id:String(project), selection_ref:reference, mode,
      environment_id:environment ? String(environment) : undefined, candidate:planId ?? undefined,
      order:mode === "sequence" ? ids.join(",") : undefined, id:undefined, result_id:undefined, result_case:undefined, levels:undefined,
      retry_of:original ? String(original) : undefined,
    };
    await router.replace({query});
    if (route.query.selection_ref !== reference) return;
    detailVisible.value = false;
    pickerVisible.value = false;
    observedBuild.value = "";
    restoreSelection();
    await nextTick();
    setupPanel.value?.scrollIntoView({block:"start"});
    if (original) ElMessage.success("已带入复测范围，请预演确认。尚未发出请求。");
  } catch (e:any) { ElMessage.error(e?.message || "选例未保存，请重新核对"); }
}
const setupPanel = ref<HTMLElement>();
const selectionIds = computed(() => executionMode.value === "sequence" ? orderedIds.value :
  selectionState.value.record?.caseIds || []);

const levels = ref<string[]>(typeof route.query.levels === "string" ? route.query.levels.split(",").filter(level => ["P0", "P1", "P2", "P3"].includes(level)) : []);
const assertionIssues = shallowRef<AssertionIssue[]>([]);
const issuePanel = ref<HTMLElement>();
const previewScope = computed(() => JSON.stringify({
  project:projectId.value, environment:environmentId.value, levels:levels.value,
  reference:route.query.selection_ref, mode:executionMode.value, order:route.query.order,
  candidate:route.query.candidate, build:observedBuild.value,
}));
let scopeRevision=0;
let disposed=false;
watch(previewScope, () => { ++scopeRevision; assertionIssues.value=[]; selectionPolicyError.value=""; }, {flush:"sync"});
function assertionTarget(id:number) {
  const project = selectedEnvironment.value?.project_id ?? -1;
  const url = router.resolve({path:"/executions", query:{...route.query, project_id:project,
    id:undefined, result_case:undefined, result_id:undefined, environment_id:environmentId.value}}).fullPath;
  const returnTo = apiExecutionReturnTarget(url,project);
  return {path:"/testcases",query:{project_id:String(project), case_type:"api", case_id:String(id),
    status:"all", assertions_for:String(id), return_to:returnTo}};
}
const executions = ref<ExecutionSummary[]>([]);
const page = ref(positiveInt(route.query.page, 1));
const pageSize = ref([20, 50, 100].includes(Number(route.query.size)) ? Number(route.query.size) : 20);
const total = ref(0);
const loading = ref(true);
const running = ref(false);
watch([previewScope,()=>route.query.retry_of],()=>{ previousSteps.value=null; },{flush:"sync"});
const exporting = ref(false);
const runResult = ref("");
const runWarning = ref("");
const runResultType = ref<"success" | "warning" | "error">("success");

const triage=ref<InstanceType<typeof FailureTriage>>();
const detailVisible = ref(false);
const detailLoading = ref(false);
const detailError = ref("");
let detailSequence = 0;
const detail = ref<ExecutionDetail | null>(null);
const current = ref<Pick<ExecutionSummary, "id"> | null>(null);
const snapshotVisible = ref(false);
const snapshotRow = ref<ExecutionResult | null>(null);
const detailStatus = ref("");
const detailPage = ref(1);
const detailPageSize = 50;
const detailTotal = ref(0);
const runPanel = ref<HTMLElement | null>(null);
const locatedId = ref<number | null>(null);
const detailResults = computed(() => (detail.value?.results || []).map(row => ({
  ...row, diagnostics: parseDiagnostics(row.response_snapshot?.assertion_diagnostics_v1),
})));
const firstInView = computed(() => {
  const id = detail.value?.first_failure?.result_id;
  if (!id) return false;
  // On short chains, show the first failure in place. Longer pages retain the jump action.
  return detailResults.value.some((row, index) =>
    row.result_id === id && (id === locatedId.value || (index < 3 && row.diagnostics?.items.length)));
});
function parseDiagnostics(raw: unknown): AssertionDiagnostics | null {
  if (!raw || typeof raw !== "object") return null;
  const value = raw as Partial<AssertionDiagnostics>;
  if (value.version !== 1 || !Number.isSafeInteger(value.failed_total) || !Array.isArray(value.items) ||
      value.failed_total! < value.items.length || !value.items.every(item =>
        item && Number.isSafeInteger(item.assertion) && typeof item.field === "string" &&
        typeof item.reason === "string" && item.expected?.state && item.actual?.state)) return null;
  return value as AssertionDiagnostics;
}
type Outcome = Pick<ExecutionSummary, "outcome_warning" | "status" | "passed" | "failed" | "total" | "skipped_stale" | "skipped_conflict" | "error_code">;
function completeSuccess(run: Outcome) {
  return run.status === "completed" && !run.outcome_warning && !run.error_code && run.total > 0 && run.passed === run.total
    && run.failed === 0 && !run.skipped_conflict && !run.skipped_stale;
}
function executionTone(run: Outcome) {
  if (run.status === "completed" && !completeSuccess(run)) return run.failed > 0 ? "danger" : "warning";
  return executionStatusType(run.status);
}
function executionLabel(run: Outcome) {
  if (run.status !== "completed" || completeSuccess(run)) return executionStatusLabel(run.status);
  if (run.failed > 0) return "已完成 · 有失败";
  if (!run.total) return "无执行结果";
  if (run.outcome_warning) return "业务结果待核对";
  return run.skipped_conflict || run.skipped_stale ? "已完成 · 有跳过" : "结果待核对";
}
const firstDiagnostics = computed(() => parseDiagnostics(detail.value?.first_failure?.diagnostics));

// 通过深链或列表打开运行中的记录时，只跟踪当前抽屉。按进度变化重读当前页，保持筛选和滚动位置。
let detailTimer:number|undefined;
let seenResults:number|undefined;
const readFailures=ref(0);
const updatingDetail=ref(false);
function stopDetailWatch() {
  window.clearTimeout(detailTimer);
  detailTimer=undefined;
  readFailures.value=0;
  updatingDetail.value=false;
  seenResults=undefined;
}
function scheduleDetailRead(seq:number) {
  if (seq!==detailSequence || disposed || !detailVisible.value || detail.value?.execution.status!=="running"
      || readFailures.value>=3) return;
  window.clearTimeout(detailTimer);
  detailTimer=window.setTimeout(()=>void updateOpenRun(seq),2000);
}
async function updateOpenRun(seq:number) {
  const previous=detail.value?.execution;
  if (!previous || previous.status!=="running" || seq!==detailSequence || updatingDetail.value) return;
  const matches=()=>!disposed && seq===detailSequence && detailVisible.value && current.value?.id===previous.id;
  if (!matches()) return;
  updatingDetail.value=true;
  window.clearTimeout(detailTimer);
  try {
    const small = await getExecution(previous.id,{size:1},{silent:true});
    if (!matches()) return;
    const sameRecord=(data:ExecutionDetail)=>data.execution?.id===previous.id
      && data.execution.project_id===previous.project_id && Array.isArray(data.results);
    if (!sameRecord(small)) throw new Error();
    if (previous.status!==small.execution.status || seenResults!==small.total_results
        || previous.passed!==small.execution.passed || previous.failed!==small.execution.failed) {
      const latest=await getExecution(previous.id,{
        page:detailPage.value,size:detailPageSize,status:detailStatus.value || undefined,include_diagnostics:true,
      },{silent:true});
      if (!matches()) return;
      if (!sameRecord(latest)) throw new Error();
      detail.value=latest;
      detailTotal.value=latest.total_results ?? latest.results.length;
      seenResults=small.total_results;
      if (latest.execution.status!=="running") void load();
    }
    readFailures.value=0;
  } catch {
    if (matches()) readFailures.value++;
  } finally {
    if (matches()) {
      updatingDetail.value=false;
      scheduleDetailRead(seq);
    }
  }
}
function reconnectDetail() {
  if (updatingDetail.value) return;
  readFailures.value=0;
  void updateOpenRun(detailSequence);
}

/** 加固批次：详情结果改为服务端分页+状态过滤（原全量加载在千级结果时点击卡顿） */
async function loadDetailResults(expected?:ExecutionPosition) {
  if (!current.value) return;
  stopDetailWatch();
  const seq = ++detailSequence;
  // 由对照表查看本次结果时，核对成功再切页，保留基准、筛选和两侧原件入口。
  const keepReview=!!expected && detail.value?.execution.id===expected.execution_id && current.value.id===expected.execution_id;
  const page=expected ? Math.floor(expected.position / detailPageSize)+1 : detailPage.value;
  locatedId.value = null;
  detailLoading.value = true; detailError.value = "";
  if (!keepReview) detail.value = null;
  snapshotVisible.value = false; snapshotRow.value = null;
  try {
    const data = await getExecution(current.value.id, {
      page,
      size: detailPageSize,
      status: expected ? undefined : detailStatus.value || undefined,
      include_diagnostics: true,
    }, {silent: true});
    if (seq !== detailSequence || !detailVisible.value) return;
    const summary = data?.execution;
    const owner = summary?.project_id ?? -1;
    const scope = typeof route.query.project_id==="string" ? Number(route.query.project_id) : 0;
    if (!summary || summary.id !== current.value?.id || (scope && scope!==owner) || !Array.isArray(data.results)) {
      detailError.value = "执行编号或项目不匹配，请核对报告来源";
      return;
    }
    if (expected) {
      const entry = data.results[expected.position % detailPageSize];
      if (summary.id!==expected.execution_id || entry?.result_id!==expected.result_id ||
          entry.case_id!==expected.case_id || summary.project_id!==expected.project_id) {
        detailError.value = "结果位置或所属用例已变化，请返回报告核对";
        return;
      }
      detailStatus.value="";
      detailPage.value=page;
    }
    detail.value = data;
    detailTotal.value = data.total_results ?? (data.results || []).length;
    seenResults=detailStatus.value ? undefined : detailTotal.value;
    scheduleDetailRead(seq);
    await nextTick();
    if (seq === detailSequence && !keepReview) runPanel.value?.closest(".el-drawer__body")?.scrollTo(0, 0);
    return true;
  } catch {
    if (seq === detailSequence) detailError.value = "执行详情加载失败，请重试";
  } finally {
    if (seq === detailSequence) {
      detailLoading.value = false;
      if (keepReview && detailError.value) {
        ElMessage.warning(detailError.value);
        detailError.value = "";
      }
    }
  }
}

function sequenceStep(row:ExecutionResult,position:number) {
  const run=detail.value?.execution;
  const index=(detailPage.value-1)*detailPageSize+position;
  if (!detailStatus.value && run?.execution_mode==="sequence" && run.case_ids?.length===detailTotal.value &&
      run.total===detailTotal.value && run.case_ids[index]===row.case_id) return index+1;
}
function detailRowKey(row: ExecutionResult) { return row.result_id ?? row.case_id ?? row.status; }
function changeDetailPage(page: number) {
  if (detailPage.value === page) return;
  detailPage.value = page;
  void loadDetailResults();
}
async function locateFirstFailure() {
  const first = detail.value?.first_failure;
  if (first) await locateResult(first.result_id, first.page);
}
function locateCompared(result: number, position: number, caseId: number|null) {
  const run=detail.value?.execution;
  if (!run || detailLoading.value) return;
  return locateResult(result, Math.floor(position / detailPageSize) + 1, {
    project_id:run.project_id,execution_id:run.id,result_id:result,case_id:caseId,position,
  });
}
async function locateResult(id: number, pageNumber: number, expected?:ExecutionPosition) {
  const executionId = current.value?.id;
  if (!executionId) return;
  const failure = {result_id:id, page:pageNumber};
  if (!expected) {
    detailStatus.value="";
    detailPage.value=failure.page;
  }
  const loading = loadDetailResults(expected);
  const seq = detailSequence;
  if (!await loading) return;
  await nextTick();
  if (seq !== detailSequence || current.value?.id !== executionId || !detailVisible.value || !detail.value) return;
  const target = runPanel.value?.querySelector<HTMLElement>(`[data-result-id="${failure.result_id}"]`);
  if (!target) {
    ElMessage.warning("结果已更新，请重新定位");
    return;
  }
  locatedId.value = failure.result_id;
  await nextTick();
  if (seq !== detailSequence || !target.isConnected) return;
  const body = target.closest(".el-drawer__body");
  if (body) {
    const top = body.getBoundingClientRect().top;
    const rowTop = target.getBoundingClientRect().top - top + body.scrollTop;
    const comparison = target.querySelector(".comparison-values") || target;
    const end = comparison.getBoundingClientRect().bottom - top + body.scrollTop;
    // Extra warnings can move the first result down without hiding the actual comparison.
    const fitsAtTop = detailResults.value[0]?.result_id === failure.result_id && end <= body.clientHeight;
    body.scrollTop = fitsAtTop ? 0 : Math.max(0, rowTop - 12);
  }
  target.focus({preventScroll:true});
}

function onDetailStatusChange() {
  detailPage.value = 1;
  loadDetailResults();
}
const execProgress = ref({ done: 0, total: 0, percent: 0 });
type RunLocation = { id:number; project:number };
const previousRun=ref<RunLocation | null>(null);
let trackingRun:RunLocation | null=null;
let execPollTimer: number | null = null;

function stopExecPolling() {
  trackingRun=null;
  execProgress.value = { done:0, total:0, percent:0 };
  if (execPollTimer !== null) {
    clearInterval(execPollTimer);
    execPollTimer = null;
  }
}

function pollExecution(executionId: number, project:number, serverTimeoutSeconds?: number | null) {
  stopExecPolling();
  trackingRun={id:executionId,project};
  let failures = 0;
  const startedAt = Date.now();
  // P1-2：轮询上限使用服务端动态超时（后端 = 用例数×(环境超时+5)+120，上限 7200s），加 60s 网络余量；
  // 服务端值缺失（历史执行行）才回退本地 37 秒/用例公式。
  let capMs: number | null =
    serverTimeoutSeconds != null && serverTimeoutSeconds > 0 ? (serverTimeoutSeconds + 60) * 1000 : null;
  // Long reads may outlive an interval or a project switch. Only the current read can present a result.
  let reading = false;
  const timer = window.setInterval(async () => {
    if (reading || execPollTimer !== timer) return;
    if (capMs !== null && Date.now() - startedAt > capMs) {
      // 超过动态上限仍未收敛：任务仍在后台运行，不得报执行失败
      stopExecPolling();
      running.value = false;
      ElMessage.warning(
        `已停止本页等待：执行仍在后台运行（后台最长约 ${Math.max(11, Math.round((capMs - 60_000) / 60_000))} 分钟），可在列表点击「详情」继续查看或取消`,
      );
      await load();
      return;
    }
    try {
      reading = true;
      const detailData = await getExecution(executionId, { size: 1, include_diagnostics: true }, {silent: true});
      if (execPollTimer !== timer) return;
      failures = 0;
      const execution = detailData.execution;
      const done = detailData.total_results ?? (detailData.results || []).length;
      const serverTimeout = execution.timeout_seconds;
      if (typeof serverTimeout === "number" && serverTimeout > 0) {
        capMs = (serverTimeout + 60) * 1000;
      } else if (capMs === null) {
        capMs = Math.max(660_000, (execution.total || 0) * 37_000 + 120_000);
      }
      execProgress.value = {
        done,
        total: execution.total || 0,
        percent: execution.total > 0 ? Math.min(99, Math.round((done * 100) / execution.total)) : 0,
      };
      if (execution.status !== "running") {
        await load();
        if (execPollTimer !== timer) return;
        stopExecPolling();
        running.value = false;
        if (execution.status === "cancelled") {
          ElMessage.info("执行已取消");
          return;
        }
        if (execution.status === "failed") {
          ElMessage.error(execution.error_summary ? `执行失败：${execution.error_summary}` : "执行失败，请打开详情查看错误");
          return;
        }
        runResult.value = `执行完成：共 ${execution.total} 条，通过 ${execution.passed}，失败 ${execution.failed}${skipNote(execution.skipped_stale, execution.skipped_conflict)}`;
        runWarning.value = execution.outcome_warning || "";
        runResultType.value = completeSuccess(execution) ? "success" : "warning";
        if (!detailVisible.value || current.value?.id === executionId) await openDetail({id: executionId});
      }
    } catch {
      if (execPollTimer !== timer) return;
      failures += 1;
      if (failures >= 3) {
        stopExecPolling();
        running.value = false;
        ElMessage.error("执行状态获取失败，请刷新页面后重新查看");
      }
    } finally { reading = false; }
  }, 2000);
  execPollTimer = timer;
}

const resultStatusMap: Record<string, { label: string; type: string }> = {
  passed: { label: "通过", type: "success" },
  failed: { label: "失败", type: "danger" },
  error: { label: "错误", type: "danger" },
  skipped: { label: "跳过", type: "info" },
};

function resultStatusLabel(status: string): string {
  if (status === "passed" && detail.value && !completeSuccess(detail.value.execution)) return "仅本步通过";
  return resultStatusMap[status]?.label || status || "-";
}
function resultStatusType(status: string): string {
  if (status === "passed" && detail.value && !completeSuccess(detail.value.execution)) return "info";
  return resultStatusMap[status]?.type || "info";
}

/** B2：把失效/冲突跳过数拼成一段「（另有 N 条失效用例、M 条冲突用例已跳过）」说明。 */
function skipNote(stale?: number | null, conflict?: number | null): string {
  const parts: string[] = [];
  if (stale) parts.push(`${stale} 条失效用例`);
  if (conflict) parts.push(`${conflict} 条冲突用例`);
  return parts.length ? `（另有 ${parts.join("、")}已跳过）` : "";
}

/** projectId 语义：0=全部项目（不传参数）；-1=未归属；正整数=项目 */
function projectParam(): number | undefined {
  return projectId.value === 0 ? undefined : projectId.value ?? undefined;
}

async function searchExecutions() {
  page.value = 1;
  await persistList();
  load();
}

watch(projectId, async (value, previous) => {
  if (previous !== null && value !== previous) {
    if (execPollTimer !== null) {
      previousRun.value=trackingRun;
      stopExecPolling();
      running.value = false;
      ElMessage.info("已停止跟踪原项目，后台执行不会取消。请回原项目查看结果。");
    }
    runResult.value = "";
    runWarning.value = "";
    pickerVisible.value = false;
    detailVisible.value = false;
    page.value = 1;
    await nextTick();
    const query = {...route.query, project_id: String(value), page: "1"};
    const incoming = readApiSelection(route.query.selection_ref, value);
    if (!incoming.record) delete (query as Record<string, unknown>).environment_id;
    for (const key of ["id","result_id","result_case","coverage_ref"]) delete (query as Record<string, unknown>)[key];
    await router.replace({query});
  }
  restoreSelection();
  executions.value=[]; total.value=0;
  load();
});

async function onSizeChange(size:number) {
  pageSize.value = size;
  page.value = 1;
  await persistList();
  load();
}

let executionSequence = 0;
async function load() {
  const seq = ++executionSequence;
  loading.value = true; loadError.value = "";
  try {
    const result = await listExecutions({
      include_diagnostics: true,
      page: page.value,
      size: pageSize.value,
      project_id: projectParam(),
      keyword: keyword.value.trim() || undefined,
    });
    if (seq === executionSequence) {
      const lastPage = Math.max(1, Math.ceil(result.total / pageSize.value));
      if (page.value > lastPage) { page.value = lastPage; await persistList(); await load(); return; }
      executions.value = result.items; total.value = result.total;
    }
  } catch {
    if (seq === executionSequence) { executions.value=[]; total.value=0; loadError.value="执行记录加载失败，请重试"; }
  } finally {
    if (seq === executionSequence) loading.value = false;
  }
}

async function cancelExecutionRow(row: ExecutionSummary) {
  try {
    await ElMessageBox.confirm(
      `确认取消执行 #${row.id}？将终止正在运行的 pytest 进程（已出结果保留）。`,
      "取消执行",
      { type: "warning", confirmButtonText: "取消执行", cancelButtonText: "返回" },
    );
  } catch {
    return;
  }
  try {
    await cancelExecution(row.id);
    ElMessage.success(`执行 #${row.id} 已取消`);
    await load();
  } catch {
    /* 已由全局拦截器提示 */
  }
}

async function run() {
  if (running.value || arranging.value || !confirmSelectionSource()) return;
  assertionIssues.value=[];
  selectionPolicyError.value = "";
  if (selectionState.value.error) return;
  // 没有环境时后端会用空 Base URL 执行，结果是「不支持的协议」这类假失败；
  // 在发请求前拦住，并明确告诉用户去哪配置。
  if (!environmentId.value) {
    ElMessage.warning("请先选择执行环境（Base URL 在「环境管理」中配置）");
    return;
  }
  const plan = candidatePlan.value;
  if (plan && (plan.environment_id !== environmentId.value || observedBuild.value !== plan.build)) {
    selectionPolicyError.value = "环境或实际构建号与清单不一致，请核实部署后重新预演";
    return;
  }
  if(sequenceError.value) {ElMessage.warning(sequenceError.value);return;}
  running.value = true;
  runResult.value = "";
  runWarning.value = "";
  let expectedRevision=scopeRevision;
  try {
    // 确认时固定用户所选参数；等待弹窗期间修改控件不改变这次提交目标。
    const input = {
      ...(plan ? {candidate: {plan, observed_build: observedBuild.value}} : {}),
      environment_id: environmentId.value,
      execution_mode:executionMode.value,
      levels: hasExplicitSelection.value ? null : levels.value.length ? [...levels.value] : null,
      ...(hasExplicitSelection.value ? {case_ids:[...(executionMode.value==='sequence'?orderedIds.value:selectionState.value.record!.caseIds)]} : {}),
    };
    const preview = await previewExecution(input);
    if (disposed) return;
    if (expectedRevision !== scopeRevision) {
      running.value=false; ElMessage.warning("预演期间选择已变化，请重新预演"); return;
    }
    if (preview.candidate_plan_id !== plan?.plan_id) {
      selectionPolicyError.value = "预演未确认当前清单，已停止提交。请刷新后重新核对";
      running.value = false;
      return;
    }
    const selected = selectedEnvironment.value;
    // Compare what the operator sees with the submitted plan and the selected target.
    // A sequence may deliberately contain repeated IDs. Independent runs may not.
    const ids = preview.case_ids;
    const validRows = Array.isArray(ids) && Array.isArray(preview.cases) &&
      ids.length === preview.total && preview.cases.length === ids.length &&
      ids.every((id, index) => Number.isSafeInteger(id) && id > 0 && preview.cases[index]?.id === id) &&
      (input.execution_mode === "sequence" || new Set(ids).size === ids.length);
    const matchesSelection = input.case_ids
      ? preview.selection_mode === "explicit" && Array.isArray(ids) &&
        JSON.stringify(input.execution_mode === "sequence" ? ids : [...ids].sort((a,b)=>a-b)) === JSON.stringify(input.case_ids)
      : preview.selection_mode === "filtered";
    const writes = preview.write_positions;
    const validTarget = selected && preview.environment_id === selected.id && preview.environment_name === selected.name
      && preview.allow_writes === Boolean(selected.allow_writes) && Array.isArray(writes)
      && (!writes.length || preview.allow_writes) && writes.every((position, index) =>
        Number.isSafeInteger(position) && position > (index ? writes[index-1] : 0) && position <= preview.total);
    if (!selected || !validTarget || preview.project_id !== (selected.project_id ?? null) || preview.base_url !== selected.base_url ||
        preview.execution_mode !== input.execution_mode || !validRows || !matchesSelection ||
        typeof preview.selection_digest !== "string" || !preview.selection_digest.trim()) {
      selectionPolicyError.value = input.case_ids
        ? "后端未确认精确选例范围，未启动；请刷新页面或等待平台更新完成"
        : "预演的项目、目标或用例明细不一致，未启动。请刷新页面重新核对";
      ElMessage.error(selectionPolicyError.value);
      running.value = false;
      return;
    }
    const invalid = new Map<number,AssertionIssue>();
    preview.cases.forEach((row,index) => {
      if (row.assertion_error == null) return;
      const issue = invalid.get(row.id) ?? {
        id:row.id, name:row.name, steps:[] as number[],
        reason:typeof row.assertion_error==="string" && row.assertion_error.trim() ? row.assertion_error : "请核对断言配置",
      };
      issue.steps.push(index+1);
      invalid.set(row.id,issue);
    });
    if (invalid.size) {
      running.value=false;
      assertionIssues.value=[...invalid.values()];
      await nextTick();
      issuePanel.value?.focus({preventScroll:true});
      issuePanel.value?.scrollIntoView({block:"start"});
      return;
    }
    if (preview.total === 0) {
      running.value = false;
      selectionPolicyError.value = `项目「${preview.project_name}」没有可执行用例。已排除失效 ${preview.skipped_stale} 条、冲突 ${preview.skipped_conflict} 条，请检查优先级和审核状态。`;
      return;
    }
    try {
      await ElMessageBox.confirm(
        h(ApiExecutionScope, { preview, plan, build: observedBuild.value }),
        "确认接口执行范围",
        { confirmButtonText: "确认并执行", cancelButtonText: "返回检查", customClass: "api-scope-box",
          closeOnClickModal: false, autofocus: false },
      );
    } catch {
      running.value = false;
      return;
    }
    if (disposed) return;
    if (expectedRevision !== scopeRevision) {
      running.value=false; ElMessage.warning("确认期间选择已变化，请重新预演"); return;
    }
    if (!confirmSelectionSource()) { running.value=false; return; }
    previousSteps.value=null;
    observedBuild.value = "";
    expectedRevision=scopeRevision;
    const owner=selected.project_id ?? -1;
    const result = await createExecution({
      ...input,
      expected_selection_digest: preview.selection_digest,
      wait: false,
    });
    // 请求已提交。用户可以切换项目；响应与列表刷新都可能在切换后才完成。
    function leftScope() {
      if (disposed) return true;
      if (expectedRevision === scopeRevision) return false;
      running.value=false;
      if (result.execution_id) previousRun.value={id:result.execution_id, project:owner};
      return true;
    }
    if (leftScope()) return;
    if ((result.total ?? 0) === 0) {
      // 无 approved 接口用例时后端仍会建一条空执行记录，前端不能提示“已开始”误导用户
      running.value = false;
      const skipped = result.skipped_stale ?? 0;
      const conflict = result.skipped_conflict ?? 0;
      ElMessage.warning(
        skipped > 0 || conflict > 0
          ? `没有可执行的用例：${[skipped ? `${skipped} 条失效用例` : "", conflict ? `${conflict} 条冲突用例` : ""].filter(Boolean).join("、")}已安全跳过，请确认剩余用例已复核通过且无未解决冲突`
          : "没有可执行的用例：请先确认接口用例已复核通过，并在「环境管理」配置执行环境",
      );
      page.value = 1;
      await load();
      return;
    }
    if (result.status === "running") {
      // 后台分支：ExecutionBackgroundResponse（status 字面量 "running"）；非空 execution_id 由契约保证。
      // P2-4：启动提示披露失效/冲突用例跳过数，区分「未执行」与「执行失败」
      const skipped = result.skipped_stale ?? 0;
      const conflict = result.skipped_conflict ?? 0;
      const skipParts = [skipped ? `跳过失效 ${skipped} 条` : "", conflict ? `跳过冲突 ${conflict} 条` : ""].filter(Boolean).join("，");
      ElMessage.info(
        `执行已开始（后台）：共 ${result.total} 条用例${skipParts ? `，${skipParts}` : ""}`,
      );
      page.value = 1;
      await load();
      if (!leftScope()) pollExecution(result.execution_id, owner, result.timeout_seconds);
      return;
    }
    // 同步兜底（wait 路径）
    if (result.status === "failed") {
      ElMessage.error("执行失败，请打开详情查看错误");
    } else {
      runResult.value = `执行完成：共 ${result.total} 条，通过 ${result.passed ?? 0}，失败 ${result.failed ?? 0}${skipNote(result.skipped_stale, result.skipped_conflict)}`;
      runResultType.value = completeSuccess({...result, status:result.status || "", error_code:result.error_code || ""}) ? "success" : "warning";
    }
    running.value = false;
    page.value = 1;
    await load();
    if (!leftScope() && result.execution_id) {
      const row = executions.value.find((item) => item.id === result.execution_id);
      if (row) {
        await openDetail(row);
      }
    }
  } catch (error: any) {
    running.value = false;
    if (disposed || expectedRevision!==scopeRevision) return;
    if (error?.response?.data?.detail) {
      const detail = error?.response?.data?.detail;
      selectionPolicyError.value = typeof detail === "string" ? detail : detail?.message ? [detail.message, ...(detail.errors || [])].join("；") : "预演或执行失败，请检查选择后重试";
    }
    // 拦截器已提示具体错误（如 429 并发上限）；仅在未提示时兜底，避免双重泛化提示
    if (!error?.__apiMessageShown) ElMessage.error("执行失败，请查看后端日志");
  }
}

async function retryDetail() {
  const id = current.value?.id;
  if (!id) return;
  if (route.query.id!==String(id) || route.query.result_id===undefined) return loadDetailResults();
  const seq=++detailSequence;
  detailLoading.value=true; detail.value=null; detailError.value=""; locatedId.value=null;
  const parse=(key:string)=>typeof route.query[key]==="string" ? positiveInt(route.query[key],0) : 0;
  const project=route.query.project_id==="-1"?-1:parse("project_id");
  const result=parse("result_id");
  const cid=route.query.result_case===undefined?undefined:parse("result_case");
  try {
    if (!project || !result || cid===0) throw new Error();
    const position=await resultPosition(id,result,project);
    if (seq!==detailSequence || !detailVisible.value) return;
    if (!positionMatches(position,project,id,result,cid)) throw new Error();
    await locateResult(result,Math.floor(position.position/detailPageSize)+1,position);
  } catch {
    if (seq===detailSequence) detailError.value="未找到属于当前项目和执行的指定结果，请返回报告核对";
  } finally { if (seq===detailSequence) detailLoading.value=false; }
}
async function openDetail(row: Pick<ExecutionSummary, "id">) {
  current.value = row;
  snapshotVisible.value = false; snapshotRow.value = null;
  if (route.query.id !== String(row.id)) void router.replace({query:{...route.query, id:String(row.id), result_id:undefined, result_case:undefined}});
  detailStatus.value = "";
  detailPage.value = 1;
  detailTotal.value = 0;
  detail.value = null;
  detailVisible.value = true;
  await retryDetail();
}

function showSnapshot(row: ExecutionResult) {
  snapshotRow.value = row;
  snapshotVisible.value = true;
}

async function exportScripts() {
  exporting.value = true;
  try {
    const result = await exportPytestScript({
      output: "storage/exports/exported_tests.py",
      environment_id: environmentId.value || null,
    });
    ElMessage.success(`已导出 ${result.cases} 条到 ${result.output}`);
  } catch {
    /* 已由全局 axios 拦截器提示 */
  } finally {
    exporting.value = false;
  }
}

watch(
  [() => route.query.project_id, () => route.query.selection_ref, () => route.query.candidate, hasExplicitSelection],
  ([project, reference], [previousProject, previousReference]) => {
    // Normalize after ProjectFilter's URL update; do not race two query replacements.
    // A new handoff may change both project and reference and must remain intact.
    if (project !== previousProject && reference !== undefined && reference === previousReference) {
      void clearSelection();
      ElMessage.warning("切换项目已清除原精确选择，请重新选择用例和环境");
    } else restoreSelection();
  },
);
onMounted(async () => {
  restoreSelection();
  // ProjectFilter hydration triggers the sole initial list/environment load.
  await openDetailFromQuery();
});

// 方案 60 §5.3：同一路由内仅 query 变化（如工作台多行执行动态连续点击）时也重开详情
watch(
  [() => route.query.id,() => route.query.result_id,() => route.query.result_case],
  ([id],[old]) => {
    if (id === undefined) detailVisible.value = false;
    else if (id===old && detailVisible.value) void retryDetail();
    else void openDetailFromQuery();
  },
);

watch(detailVisible, (visible) => {
  if (!visible) {
    stopDetailWatch();
    ++detailSequence; detailLoading.value = false;
    const query = {...route.query}; delete query.id; delete query.result_id; delete query.result_case;
    if (route.query.id !== undefined) void router.replace({query});
  }
});
onUnmounted(() => { disposed=true; stopExecPolling(); stopDetailWatch(); ++detailSequence; });

/**
 * 执行详情深链：?id= 直达；错误与重试由统一详情加载器处理。
 * 不能用「total === 0 || id > total」预判不存在：total 是当前项目筛选/分页后的条数，而 id 是全局自增，
 * 项目筛选下几乎必然 id > total，会把工作台「定位失败」/分享链接直接挡掉（复制 E2ERunsView 修复）。
 */
async function openDetailFromQuery() {
  const idParam = route.query.id;
  if (detailVisible.value && current.value?.id === Number(idParam)) return;
  if (idParam === undefined) return;
  const id = Number(idParam);
  if (typeof idParam!=="string" || !Number.isSafeInteger(id) || id<=0 || String(id)!==idParam) return;
  await openDetail({id});
}
</script>

<style scoped>
.detail-follow { display:flex; flex-wrap:wrap; gap:6px 12px; align-items:center; margin-bottom:10px; padding:8px 12px; font-size:13px; line-height:1.6; border-radius:6px; background:var(--el-color-primary-light-9); color:var(--app-text-secondary); }
.assertion-issues { padding: 14px 16px; border-radius: 8px; border: 1px solid var(--el-color-danger-light-7); background: var(--el-color-danger-light-9); line-height: 1.6; overflow-wrap: anywhere; }
.assertion-issues h3 { font-size: 15px; color: var(--app-danger-text); margin: 0; }
.assertion-issues p { margin: 3px 0; font-size: 13px; }
.result-list .located-result { outline:2px solid var(--el-color-primary); outline-offset:-2px; padding-inline:10px; }
.located-number { font-size:13px; font-weight:600; color:var(--el-color-primary); }
h2 { margin: 0; font-size: 16px; color: var(--el-text-color-primary); }
h2 .muted { font-size: 13px; font-weight: 400; margin-left: 8px; }
.execution-setup, .execution-history { min-width: 0; background: var(--el-bg-color); border: 1px solid var(--el-border-color-lighter); border-radius: 10px; padding: 18px; margin-bottom: 16px; }
.setup-heading, .history-heading { display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 14px; margin-bottom: 18px; }
.project-context { margin: 7px 0 0; overflow-wrap: anywhere; }
.setup-heading > div { min-width: 0; flex: 1 1 260px; }
.quick-links, .history-tools, .execution-actions { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
.quick-link { display: inline-flex; align-items: center; gap: 7px; padding: 8px 12px; color: var(--el-color-primary); background: var(--el-color-primary-light-9); border: 1px solid var(--el-color-primary-light-7); border-radius: 6px; font-size: 13px; text-decoration: none; line-height: 18px; }
.quick-link:hover { background: var(--el-color-primary-light-8); border-color: var(--el-color-primary); }
.quick-link:focus-visible, .asset-link:focus-visible, summary:focus-visible { outline: 2px solid var(--el-color-primary); outline-offset: 3px; }
.asset-link { color: var(--el-color-primary); text-decoration: none; }
.asset-link:hover { text-decoration: underline; }
.execution-fields { display: grid; grid-template-columns: minmax(190px, 1fr) minmax(240px, 1.3fr) minmax(180px, .8fr) auto; align-items: start; gap: 16px; }
.execution-actions { margin-top: 27px; }
.execution-field { min-width: 0; display: flex; flex-direction: column; gap: 8px; font-size: 13px; }
.execution-field :deep(.el-select) { width: 100% !important; }
.execution-actions :deep(.el-button), .history-tools :deep(.el-button) { margin-left: 0; }
.scope-summary { display: flex; align-items: center; flex-wrap: wrap; gap: 12px; margin-top: 18px; font-size: 13px; }
.candidate-scope { margin: 14px 0; display: flex; align-items: center; flex-wrap: wrap; gap: 8px 16px; padding: 12px; background: var(--el-color-primary-light-9); border-radius: 6px; overflow-wrap: anywhere; }
.candidate-scope label { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.candidate-scope .el-input { max-width: 220px; }
.candidate-scope small { flex-basis: 100%; color: var(--el-text-color-regular); }
.selection-ids { flex-basis: 100%; }
.selection-ids p { max-height: 100px; overflow: auto; overflow-wrap: anywhere; color: var(--el-text-color-secondary); }
summary { cursor: pointer; color: var(--el-text-color-secondary); font-size: 13px; }
.execution-help { border-top: 1px solid var(--el-border-color-lighter); margin-top: 14px; padding-top: 12px; }
.execution-help p { color: var(--el-text-color-secondary); font-size: 13px; line-height: 1.7; }
.history-tools .el-input { width: 240px; }
.case-counts { display: flex; flex-wrap: wrap; gap: 10px; font-variant-numeric: tabular-nums; }
.failed-count { color: var(--el-color-danger); font-weight: 600; }
.project-tag { max-width: 100%; }
.project-tag :deep(.el-tag__content) { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.json { white-space: pre-wrap; overflow-wrap: anywhere; max-height: 50vh; overflow: auto; }
:deep(.el-pagination) { flex-wrap: wrap; gap: 8px; }
@media (max-width: 1280px) { .execution-fields { grid-template-columns: repeat(2, minmax(0, 1fr)); } }
@media (max-width: 720px) { .execution-actions { margin-top: 0; } .execution-fields { grid-template-columns: minmax(0, 1fr); } .execution-setup, .execution-history { padding: 12px; } .history-tools .el-input { width: 100%; } }

.sequence-config { margin-top: 14px; font-size: 13px; }
.sequence-config > span { display: inline-block; padding-right: 8px; }
.sequence-config :deep(.el-radio-group) { vertical-align: middle; }
.history-list article { padding: 12px 0; border-top: 1px solid var(--app-border); overflow-wrap: anywhere; }
.history-list .run-name { margin: 4px 0; font-weight: 500; }
.history-list .case-counts { font-size: 13px; margin-top: 8px; }
.history-list .result-heading .el-tag { margin-right: auto; }
.history-list .result-heading .el-button { margin-left: 0; }

:global(.run-detail-drawer .el-drawer__header) {
  margin: 0; padding: 16px 22px; border-bottom: 1px solid var(--app-border);
}
:global(.run-detail-drawer .el-drawer__body) { background: var(--app-bg); padding: 18px 22px 28px; }
.run-title, .run-stats, .result-heading, .result-toolbar, .summary-heading, .run-metadata, .snapshot-note, .first-label {
  display: flex; align-items: center; gap: 8px;
}
.run-title, .run-metadata, .result-heading { flex-wrap: wrap; }
.run-title h2 { font-size: 17px; }
.run-title h2 span { color: var(--app-text-secondary); padding-left: 2px; font-variant-numeric: tabular-nums; }
.detail-loading { min-height: 110px; }
.run-panel { color: var(--app-text-primary); font-size: 14px; line-height: 1.5; overflow-wrap: anywhere; }
.run-panel :deep(.el-alert) { margin: 12px 0; }
.run-overview { display: flex; flex-wrap: wrap; gap: 8px 18px; align-items: center; justify-content: space-between; }
.run-stats { color: var(--app-text-secondary); font-size: 13px; gap: 0; }
.run-stats span { display: flex; gap: 8px; align-items: center; }
.run-stats span + span { margin-left: 18px; border-left: 1px solid var(--app-border-strong); padding-left: 18px; }
.run-stats b { font-size: 18px; color: var(--app-text-primary); font-variant-numeric: tabular-nums; line-height: 20px; }
.run-stats .has-failures, .run-stats .has-failures b, .first-label { color: var(--app-danger-text); }
.run-info { color: var(--app-text-secondary); font-size: 13px; min-width: 0; }
.run-info[open] { width: 100%; }
.run-info div, .run-info code { display: block; margin-top: 6px; }
.run-info code, .json { border-radius: var(--radius-sm); padding: 12px; background: var(--app-fill); border: 1px solid var(--app-border); }
.evidence-notice { display:flex; align-items:flex-start; gap:6px; margin:10px 0; padding:8px 10px; background:var(--el-color-warning-light-9); border-radius:8px; color:var(--el-color-warning-dark-2); font-size:13px; line-height:1.55; }
.evidence-notice svg { flex:none; margin-top:2px; }
.run-notice { margin: 10px 0; font-size: 13px; }
.diagnostic-summary, .result-card, .empty-results {
  padding: 0 16px; background: var(--app-card-bg); border: 1px solid var(--app-border); border-radius: var(--radius-lg);
}
.diagnostic-summary, .first-failure { box-shadow: inset 3px 0 var(--app-danger), var(--shadow-sm); }
.diagnostic-summary { margin-top: 16px; }
.summary-heading { padding: 14px 0; gap: 10px; }
.summary-heading strong { font-size: 15px; }
.summary-heading > svg { flex-shrink: 0; color: var(--app-danger); }
.summary-heading .el-button { margin-left: auto; padding-inline: 12px; }
.run-metadata { gap: 3px 12px; color: var(--app-text-secondary); font-size: 12px; font-variant-numeric: tabular-nums; }
.result-toolbar { justify-content: space-between; margin: 20px 0 8px; }
.result-toolbar .el-select { width: 128px; }
.snapshot-note, .historical-hint { font-size: 12px; color: var(--app-text-secondary); margin: 0 0 12px; }
.snapshot-note { align-items: flex-start; gap: 5px; line-height: 18px; }
.snapshot-note svg { flex-shrink: 0; margin-top: 1px; }
.result-list { display: grid; grid-template-columns: minmax(0, 1fr); gap: 8px; }
.result-heading { gap: 6px 14px; padding: 10px 0; }
.result-heading .el-button { min-height: 28px; font-size: 13px; }
.result-heading .asset-link { font-size: 14px; font-weight: 500; }
.first-label { gap: 4px; font-size: 13px; font-weight: 600; }
.result-card .run-metadata { margin-left: auto; }
.result-card:focus { outline: none; }
.result-card:focus-visible { outline: 2px solid var(--app-focus-ring); outline-offset: 1px; }
.raw-error { font-size: 13px; padding: 0 0 10px; }
.raw-error summary { width: fit-content; line-height: 24px; }
.raw-error div, .row-error { background: var(--app-fill); border-radius: var(--radius-sm); padding: 10px; white-space: pre-wrap; }
.raw-error div { margin-top: 6px; }
.row-error { margin-bottom: 12px; }
.empty-results { padding-block: 24px; text-align: center; color: var(--app-text-secondary); }
.run-panel :deep(.el-pagination) { justify-content: flex-end; margin-top: 14px; }
@media (max-width: 760px) {
  :global(.run-detail-drawer .el-drawer__header) { padding: 14px 16px; }
  :global(.run-detail-drawer .el-drawer__body) { padding: 16px 14px 24px; }
  .execution-actions .el-button { flex: 1; }
  .history-tools, .quick-links { width: 100%; }
  .history-tools .el-button { flex: 1; padding-inline: 8px; }
  .quick-link { flex: 1 1 auto; justify-content: center; padding-inline: 6px; }
  .run-info summary, .raw-error summary { line-height: 30px; }
  .run-overview { gap: 4px 12px; }
  .diagnostic-summary { margin-top: 8px; }
  .diagnostic-summary, .result-card { padding-inline: 12px; }
  .summary-heading { padding-block: 12px; gap: 6px; }
  .summary-heading .run-metadata { gap: 2px 8px; }
  .summary-heading > svg { align-self: flex-start; margin-top: 2px; }
  .result-heading { gap: 2px 10px; padding-block: 10px 6px; }
  .result-card .run-metadata { margin: 0 auto 0 0; flex: 1 1 50%; }
  .result-card .asset-link { margin-left: auto; }
  .result-card .el-button { min-height: 32px; }
  .result-card .result-heading { display: grid; grid-template-columns: auto auto 1fr; }
  .result-card .result-heading .asset-link { grid-column: -2; justify-self: end; }
  .result-card .result-heading .run-metadata { grid-row: 2; grid-column: 1 / 3; }
  .result-card .result-heading .el-button { grid-area: 2 / -2; justify-self: end; }
}
@media (max-width: 374px) {
  .summary-heading > svg { display: none; }
  .summary-heading .el-button { padding-inline: 7px; }
  .summary-heading strong { font-size: 14px; }
  .result-card .result-heading { gap: 4px 6px; }
  .result-card .run-metadata { gap: 2px 7px; }
  .run-stats span + span { padding-left: 12px; margin-left: 12px; }
}
</style>
