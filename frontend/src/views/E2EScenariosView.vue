<template>
  <div class="page">
    <ReviewReturn v-if="!drawerVisible" :pending="saving || approveBusy" />
    <E2EGuide :step="2" :project="projects.find(item => item.id === projectId)" />
    <el-alert v-if="linkError" :title="linkError" type="warning" :closable="false">
      <el-button v-if="backToFailure" type="primary" link @click="router.push(backToFailure)">返回原报告</el-button>
      <el-button v-if="staleScene" type="primary" link @click="openLatest">查看当前版本</el-button>
      <template v-if="canRetryLink">
        <el-button type="primary" link @click="openLink">重试加载详情</el-button>
        <el-button link @click="clearLink(); linkError = ''">返回列表</el-button>
      </template>
    </el-alert>
    <div v-if="switching" role="status" class="muted">正在核对链接中的项目和编号…</div>
    <div class="toolbar">
      <!-- docs/plans/51 §2.7：只有场景页默认「全部项目」；其他 ProjectFilter 调用页保持历史默认（第一个项目） -->
      <ProjectFilter v-model="projectId" default-scope="all" @ready="(list) => (projects = list)" />
      <el-input v-model="keyword" :disabled="projectId === null" clearable aria-label="搜索场景"
        placeholder="名称、标识、模块或 #编号" style="width: min(100%, 284px)" maxlength="255"
        @keyup.enter="search" @clear="search">
        <template #append><el-button aria-label="搜索" :disabled="projectId === null" :icon="Search" @click="search" /></template>
      </el-input>
      <el-select v-model="reviewFilter" placeholder="全部审核状态" aria-label="按审核状态筛选" clearable :value-on-clear="''"
        style="width: 150px" @change="onReviewFilterChange">
        <el-option label="草稿（待审核）" value="draft" />
        <el-option label="已通过" value="approved" />
      </el-select>
      <el-button type="primary" :disabled="projectId === null" @click="openCreate">新建测试场景</el-button>
      <el-button :disabled="projectId === null" @click="aiDialogVisible = true">AI 从需求生成草稿</el-button>
      <el-button :disabled="projectId === null" @click="goSource">智能发现</el-button>
      <el-button :disabled="projectId === null" :loading="loading" @click="load">刷新</el-button>
    </div>
    <div v-if="projectId !== null && !listError" class="scene-tools">
      <template v-if="selected.length">
        <strong>选中 {{ selected.length }} 个场景</strong>
        <el-button type="success" plain size="small" :disabled="loading" @click="bulkAction = 'approve'">批量通过（{{ selected.length }}）</el-button>
        <el-button type="danger" plain size="small" :disabled="loading" @click="bulkAction = 'reject'">批量驳回（{{ selected.length }}）</el-button>
      </template>
      <template v-else>
        <span v-if="!loading">共 {{ total }} 个场景</span>
        <el-button v-if="statsLoaded && pendingReview > 0 && !reviewFilter && !reqFilter && !sourceCase && !applied"
          link type="primary" @click="reviewFilter='draft';onReviewFilterChange()">待审核 {{ pendingReview }}</el-button>
        <span v-if="total" class="muted">勾选可批量审核。执行前需通过审核并启用场景。</span>
      </template>
      <el-button v-if="hasActiveFilters" link type="primary" @click="clearFilters">重置条件</el-button>
    </div>
    <div v-if="sourceCase" class="scene-tools">
      来源用例 #{{ sourceCase }}
      <el-button link type="primary" @click="applyQueryPatch({source_test_case_id:null})">清除来源筛选</el-button>
    </div>
    <div v-if="reqFilter" class="muted" style="margin-bottom: 10px; font-size: 12px">
      正在按需求筛选：
      <el-tag size="small" closable type="info" @close="clearReqFilter">
        {{ reqFilterTitle || `需求 #${reqFilter}` }}
      </el-tag>
      <el-button link type="primary" size="small" @click="clearReqFilter">清除筛选</el-button>
    </div>
    <AssetOwnershipReview v-if="projectId === -1" :projects="projects" kind="scenarios" @assigned="load" />
    <el-alert v-if="listError" type="error" :closable="false" title="场景加载失败，请重试后再操作。">
      <el-button link type="primary" @click="load">重新加载场景</el-button>
    </el-alert>
    <el-table v-else-if="projectId !== null" class="scene-table" :class="{compact: narrow}" :data="items"
      v-loading="loading" size="small" row-key="id" @selection-change="onSelectionChange">
      <el-table-column type="selection" width="38" />
      <el-table-column>
        <template #header>
          <span v-if="narrow">全选本页</span>
          <div v-else class="scene-grid">
            <span>场景与版本</span><span>审核与执行</span><span>来源与验证</span><span>操作</span>
          </div>
        </template>
        <template #default="{ row }">
          <div class="scene-grid">
            <div>
              <strong>{{ row.name }}</strong>
              <div class="muted">#{{ row.id }} · v{{ row.current_version }} · {{ row.code }}</div>
              <div v-if="narrow || isAllProjects" class="muted">{{ projectNameOf(row.project_id, projects) }}</div>
              <div class="muted">
                {{ row.module || "未分模块" }} · {{ row.priority }} ·
                <span :class="{caution: (row.steps?.length || 0) >= 50}">{{ row.steps?.length || 0 }} 步</span>
              </div>
            </div>
            <div>
              <div class="scene-line">
                <el-tag :type="row.review_status === 'approved' ? 'success' : 'info'" size="small">
                  {{ row.review_status === "approved" ? "已通过" : "草稿" }}
                </el-tag>
                <el-tag v-if="!row.enabled" type="info" size="small">停用</el-tag>
                <el-tooltip v-if="!row.readiness?.ready" placement="top">
                  <template #content>
                    <div v-for="reason in row.readiness?.reasons || []" :key="reason">{{ reason }}</div>
                  </template>
                  <el-tag type="warning" size="small" tabindex="0">待完善</el-tag>
                </el-tooltip>
                <span v-else-if="row.enabled" class="muted">步骤就绪</span>
              </div>
              <div v-if="row.requires_isolation || row.requires_write" class="caution">需隔离环境{{ row.requires_write ? " · 写操作" : "" }}</div>
              <span v-else class="muted">{{ row.requires_isolation === false ? "无主动交互" : "执行条件待校验" }}</span>
            </div>
            <div>
              <div class="scene-line">
                <span>{{ sourceTitle(row) }}</span>
                <el-tag v-if="row.legacy_ai_unverified" size="small" type="warning">旧 AI 未验证</el-tag>
              </div>
              <div v-if="sourceId(row.source_test_case_id)">
                <router-link :to="{path:'/testcases',query:{case_id:sourceId(row.source_test_case_id)}}">
                  用例 #{{ row.source_test_case_id }} {{ row.source_test_case_title }}
                </router-link>
              </div>
              <div v-if="sourceId(row.requirement_id)">
                <span v-if="row.requirement_deleted" class="muted">{{ row.requirement_title || "需求 #" + row.requirement_id }}（已删除）</span>
                <router-link v-else :to="{path:'/requirements',query:{requirement_id:sourceId(row.requirement_id)}}">
                  {{ row.requirement_title || "需求 #" + row.requirement_id }}
                </router-link>
              </div>
              <div v-if="row.verification && Object.keys(row.verification).length" class="muted">
                定位 {{ verificationLabel(row.verification.locator?.state) }} · 断言 {{ verificationLabel(row.verification.assertion?.state) }}
              </div>
            </div>
            <div class="scene-actions">
              <el-button link type="primary" @click="openEdit(row)">编辑</el-button>
              <el-button v-if="row.review_status === 'approved'" link type="primary" :disabled="!row.enabled" @click="openExecute(row)">执行</el-button>
              <el-button v-else link type="success" @click="approve(row)">通过审核</el-button>
              <el-button link @click="openHistory(row)">版本</el-button>
              <el-button link @click="cloneScenario(row)">复制</el-button>
              <el-button link type="danger" @click="rejectScenario(row)">驳回</el-button>
              <el-button link type="danger" @click="remove(row)">删除</el-button>
            </div>
          </div>
        </template>
      </el-table-column>
      <template #empty>
        <el-empty v-if="!loading" :description="emptyText" :image-size="70">
          <el-button v-if="applied" @click="clearSearch">清除搜索</el-button>
          <el-button v-else-if="hasActiveFilters" @click="clearFilters">清除筛选</el-button>
          <template v-else>
            <el-button type="primary" @click="openCreate">手动编写场景</el-button>
            <el-button @click="goSource">从源码发现</el-button>
          </template>
        </el-empty>
      </template>
    </el-table>
    <el-pagination v-if="total > size" :current-page="page" :page-size="size" :total="total" :small="narrow"
      :pager-count="narrow ? 5 : 7" :layout="narrow ? 'prev,pager,next' : 'prev,pager,next,total'"
      style="margin-top: 12px; justify-content: flex-end" @current-change="changePage" />

    <el-dialog v-model="executeVisible" title="执行测试场景" width="min(710px, 96vw)" top="3vh"
      :close-on-click-modal="false" :show-close="!executing" :close-on-press-escape="!executing" destroy-on-close>
      <el-form label-width="100px" :label-position="narrow ? 'top' : 'right'" :disabled="executing">
        <el-form-item label="场景">
          <span class="trial-name">{{ executeForm.name }} · #{{ executeForm.scenario_id }}</span>
          <span class="muted" style="margin-left: 8px">打开时 v{{ executeForm.version }} · 单场景试运行</span>
          <div v-if="trialOrigin" class="origin-note">
            原报告 #{{ trialOrigin.runId }} · v{{ trialOrigin.version }}。请核对当前环境和模式。{{ trialOrigin.suite ? "仅试运行此场景，不执行整条业务链。" : "" }}
          </div>
        </el-form-item>
        <el-form-item label="环境" required>
          <WebAssetSelect v-if="executeVisible" v-model="executeForm.environment_id" kind="environment"
            :project="executeForm.project_id ?? 0" :projects="projects" :auto-only="!!executeForm.project_id" :preferred="trialOrigin?.environment"
            allow-setup @picked="trialEnvironment = $event" />
        </el-form-item>
        <el-form-item label="执行模式">
          <el-select v-model="executeForm.execution_mode" style="width: 100%">
            <el-option label="冒烟（关键路径，不执行循环）" value="smoke" />
            <el-option label="回归（完整流程，含循环）" value="regression" />
          </el-select>
        </el-form-item>
        <el-form-item label="浏览器运行模式">
          <div style="width: 100%">
            <div style="display: flex; align-items: center; gap: 10px">
              <el-switch v-model="executeForm.headless" />
              <span :style="{ color: executeForm.headless ? 'var(--app-text-primary)' : 'var(--app-warning-text)', fontWeight: 500 }">
                {{ executeForm.headless ? "无头模式（后台运行，不显示浏览器窗口）" : "有头模式（显示浏览器窗口，调试用）" }}
              </span>
            </div>
            <div class="muted" style="line-height: 1.6; margin-top: 4px">
              默认开启无头模式。关闭后将显示浏览器窗口，适用于测试调试；仅本次执行生效，不影响后续任务默认配置。
            </div>
          </div>
        </el-form-item>
      </el-form>
      <WebRunPreview v-if="executeVisible" ref="trialPreview" :scenario-id="executeForm.scenario_id"
        :expected-version="executeForm.version" :env-id="executeForm.environment_id" :mode="executeForm.execution_mode"
        :locked="executing" @ready="trialKey = $event" @review="reviewTrial" />
      <template #footer>
        <el-button :disabled="executing" @click="executeVisible = false">取消</el-button>
        <el-button type="primary" :loading="executing" :disabled="!trialKey" @click="executeScenario">执行</el-button>
      </template>
    </el-dialog>

    <WebDraftDialog v-if="aiDialogVisible" :projects="projects" :project-id="projectId"
      @close="aiDialogVisible = false" @saved="draftSaved" />

    <WebBulkReview v-if="bulkAction" :rows="selected" :action="bulkAction" :projects="projects"
      @close="bulkAction = undefined" @reload="reloadAfterReview" />

    <el-dialog v-model="probeVisible" title="页面探测与定位器验证（不执行场景动作）" width="min(920px, 96vw)">
      <div v-loading="probeLoading">
        <template v-if="probeResult">
          <el-alert
            :type="probeResult.status === 'PASSED' ? 'success' : 'warning'"
            :closable="false"
            show-icon
            :title="`探测结果：${probeResult.status}；定位器 ${probeResult.summary.verified} 已验证 / ${probeResult.summary.not_found} 未找到 / ${probeResult.summary.multiple} 多匹配 / ${probeResult.summary.low_confidence} 低置信`"
            style="margin-bottom: 10px"
          />
          <el-descriptions :column="3" border size="small" style="margin-bottom: 10px">
            <el-descriptions-item label="页面">{{ probeResult.page.title || "—" }}</el-descriptions-item>
            <el-descriptions-item label="URL">{{ probeResult.page.url || "—" }}</el-descriptions-item>
            <el-descriptions-item label="可交互元素">{{ probeResult.page.element_count }}</el-descriptions-item>
          </el-descriptions>
          <h4>定位器验证（{{ probeResult.checks.length }}）</h4>
          <el-table :data="probeResult.checks" size="small" max-height="240">
            <el-table-column prop="index" label="步骤" width="60" />
            <el-table-column prop="action" label="动作" width="100" />
            <el-table-column label="定位器" min-width="220">
              <template #default="{ row }">
                {{ row.locator?.type }} {{ row.locator?.name || row.locator?.value || row.locator?.role || "" }}
                <el-tag v-if="row.scope" size="small" type="info" style="margin-left: 4px">作用域</el-tag>
                <el-tag v-if="row.match && row.match !== 'unique'" size="small" type="info" style="margin-left: 4px">{{ row.match }}</el-tag>
              </template>
            </el-table-column>
            <el-table-column label="状态" width="120">
              <template #default="{ row }">
                <el-tag size="small" :type="row.status === 'verified' ? 'success' : 'warning'">{{ probeStatusLabel(row.status) }}</el-tag>
              </template>
            </el-table-column>
            <el-table-column prop="match_count" label="匹配数" width="70" />
            <el-table-column label="可见" width="60">
              <template #default="{ row }">{{ row.visible ? "是" : "否" }}</template>
            </el-table-column>
          </el-table>
          <h4 style="margin-top: 10px">页面元素（前 {{ Math.min((probeResult.page.elements || []).length, 30) }}）</h4>
          <el-table :data="(probeResult.page.elements || []).slice(0, 30)" size="small" max-height="220">
            <el-table-column prop="tag" label="标签" width="70" />
            <el-table-column prop="role" label="role" width="80" />
            <el-table-column prop="text" label="文本" min-width="160" />
            <el-table-column prop="id" label="id" width="100" />
            <el-table-column prop="data_testid" label="data-testid" width="120" />
            <el-table-column prop="visible" label="可见" width="60">
              <template #default="{ row }">{{ row.visible ? "是" : "否" }}</template>
            </el-table-column>
          </el-table>
          <div v-if="probeResult.screenshot_data_url" style="margin-top: 10px">
            <h4>失败截图</h4>
            <img :src="probeResult.screenshot_data_url" alt="探测失败截图" style="max-width: 100%; border: 1px solid #ddd" />
          </div>
          <el-collapse v-if="probeResult.dom_excerpt" style="margin-top: 10px">
            <el-collapse-item title="DOM 文本摘要">
              <pre style="white-space: pre-wrap; font-size: 12px">{{ probeResult.dom_excerpt }}</pre>
            </el-collapse-item>
          </el-collapse>
        </template>
      </div>
      <template #footer><el-button @click="probeVisible = false">关闭</el-button></template>
    </el-dialog>

    <el-dialog v-model="approveVisible" title="审核 AI 场景（人工确认，不等于验证）" width="min(640px, 96vw)" class="web-approve">
      <template v-if="approveRow">
        <el-alert type="info" :closable="false" show-icon style="margin-bottom: 10px"
          title="通过后场景可加入套件执行；以下确认项只表示人工已核对，不代表浏览器已验证。" />
        <div style="display: grid; gap: 6px">
          <el-checkbox v-model="approveAcks.locators">已人工校对定位器（未验证）</el-checkbox>
          <el-checkbox v-model="approveAcks.assertions">已人工确认断言有来源依据</el-checkbox>
          <el-checkbox v-if="approveRow.requires_write" v-model="approveAcks.cleanup">已人工确认清理步骤会真实删除/复位测试数据</el-checkbox>
          <el-checkbox v-if="approveRow.verification?.navigation?.ack_required" v-model="approveAcks.navigation">已确认无环境绝对 URL 的导航目标</el-checkbox>
          <el-checkbox v-if="approveRow.legacy_ai_unverified" v-model="approveAcks.legacy_unverified">旧 AI 草稿：已人工复核（非验证）</el-checkbox>
          <el-checkbox v-model="approveAcks.source_chain">来源链状态已确认（需求/测试点未审核或变化时必选）</el-checkbox>
          <el-checkbox v-model="approveAcks.source_version">来源用例版本变化已知悉（版本过期时必选）</el-checkbox>
        </div>
        <el-input v-model="approveReason" type="textarea" :rows="2" placeholder="审核说明（勾选任何确认项时必填）" style="margin-top: 10px" />
      </template>
      <template #footer>
        <el-button @click="approveVisible = false">取消</el-button>
        <el-button type="success" :loading="approveBusy" @click="confirmApprove">确认通过</el-button>
      </template>
    </el-dialog>

    <el-drawer v-model="drawerVisible" size="min(1120px, 100vw)" :with-header="false" :before-close="beforeCloseEditor" class="scenario-editor" @opened="locateOrigin">
      <ReviewReturn :pending="saving || approveBusy" />
      <div class="editor">
        <div class="editor-header">
          <div class="head-left">
            <el-button link @click="requestClose">← 返回列表</el-button>
            <div>
              <div class="head-title">{{ form.id ? `编辑测试场景 #${form.id}` : "新建测试场景" }}</div>
              <div class="head-sub">
                <el-tag v-if="form.id && !dirty && !saveConflict" :type="form.reviewStatus === 'approved' ? 'success' : 'info'" size="small">
                  {{ form.reviewStatus === "approved" ? "已通过" : "草稿" }}
                </el-tag>
                <span v-if="dirty" class="dirty">● 有未保存的修改</span>
                <span v-else-if="stepIssue && form.id" class="incomplete-hint">待修正</span>
                <span v-else-if="!saveConflict" class="saved">{{ form.id ? "已保存" : "新建（未保存）" }}</span>
              </div>
            </div>
          </div>
          <div class="head-right">
            <span v-if="incompleteCount + cleanupIncomplete" class="incomplete-hint">还有 {{ incompleteCount + cleanupIncomplete }} 个步骤待完善</span>
          </div>
        </div>

        <section v-if="origin && backToFailure" class="queue-nav correction" aria-label="原报告定位">
          <div>
            <strong>报告 #{{ origin.runId }} · v{{ origin.version }} · {{ origin.position }}</strong>
            <div v-if="saveConflict">请先核对最新版。</div>
            <div v-else-if="dirty">修改尚未审核，保存后需重新审核。</div>
            <div v-else-if="origin.version !== editingRow?.current_version">当前 v{{ editingRow?.current_version }} · {{ form.reviewStatus === "approved" ? "已审核，可试运行" : "已保存，请重新审核" }}</div>
            <div v-else-if="origin.cleanup || origin.phase === 'teardown'">请先回查清理结果和数据残留。</div>
            <div v-else-if="origin.round">修改此步骤会影响每一轮。</div>
            <div v-else>核对预期后再修改，保存后需重新审核。</div>
          </div>
          <el-button v-if="!textCheck && !dirty && origin.version === editingRow?.current_version" :disabled="editorBusy" link type="primary" @click="locateOrigin">定位原步骤</el-button>
          <el-button link type="primary" :disabled="editorBusy" @click="router.push(backToFailure)">返回原报告</el-button>
        </section>
        <div class="queue-nav" v-if="queueIndex >= 0">
          <strong>{{ suiteName }} · {{ queueIndex + 1 }}/{{ queue.length }} · {{ queue[queueIndex]?.label }}</strong>
          <el-button link type="primary" :disabled="queueIndex === 0 || editorBusy" @click="moveReview(-1)">上一条</el-button>
          <el-button link type="primary" :disabled="queueIndex + 1 >= queue.length || editorBusy" @click="moveReview(1)">下一条</el-button>
          <el-button plain size="small" :disabled="editorBusy" @click="backToPlan">返回执行前检查</el-button>
        </div>
        <div class="editor-body" ref="editorBody" :inert="saving || switching">
          <LocatorPreview v-if="route.query.repair && editingRow && !route.query.review_suite && route.query.scenario_id===String(editingRow.id)"
            :scene="editingRow" :scope="Number(route.query.project_id)" :token="route.query.repair"
            :dirty="dirty" :busy="editorBusy" :applied="!!repairPatch" :can-undo="repairUnchanged" :saved="repairSaved"
            @accept="applyRepair" @undo="undoRepair" @locate="focusStep" />
          <div v-if="!textCheck && (form.id || form.steps.length)" class="review-hints">
            <b>审核前核对</b>
            <span>{{ form.steps.length }} 个步骤 · {{ assertionCount }} 个断言 · {{ form.cleanup_steps.length }} 个清理步骤</span>
            <el-button link type="primary" v-if="incompleteCount || cleanupIncomplete" @click="locateIncomplete">定位首个未填完的步骤</el-button>
            <el-button link type="primary" v-if="!assertionCount" @click="addAssertion">添加结果断言</el-button>
            <span v-if="editingRow?.requires_write && !form.cleanup_steps.length" class="incomplete-hint">写操作需要真实的复位或删除步骤</span>
            <span v-if="dirty" class="muted">请先保存再审核或探测。</span>
            <section v-if="savedTextCheck" aria-label="本次检查" class="review-text">
              <div>打开 <code>{{ savedTextCheck.url }}</code></div>
              <div>检查是否完整显示「{{ savedTextCheck.text }}」</div>
            </section>
          </div>
          <details :key="'meta-' + form.id" :open="(queueIndex < 0 && !origin) || editingRow?.enabled === false" class="card">
            <summary class="card-title">场景信息 {{ form.name ? ' · ' + form.name : '' }}{{ !form.enabled ? '（停用）' : '' }}</summary>
            <div class="info-grid">
              <label class="field">
                <span class="field-label">场景名 <b class="required">*</b></span>
                <el-input v-model="form.name" aria-label="场景名" aria-required="true" placeholder="如：订单列表正常显示" />
              </label>
              <label class="field">
                <span class="field-label">场景编号 <b class="required">*</b></span>
                <el-input v-model="form.code" aria-label="场景编号" aria-required="true" placeholder="项目内唯一，如 orders-ready" />
              </label>
              <label class="field">
                <span class="field-label">所属项目</span>
                <el-select
                  v-model="form.project_id" aria-label="所属项目"
                  @change="onEditorProjectChange"
                  style="width: 100%"
                  :placeholder="isAllProjects && !form.id ? '请选择所属项目（全部项目下新建必填）' : '选择所属项目'"
                >
                  <el-option v-if="!isAllProjects || form.id" label="未归属" :value="null" />
                  <el-option
                    v-for="item in projects"
                    :key="item.id"
                    :label="item.name"
                    :value="item.id"
                    >
                      <span style="display: inline-flex; align-items: center; gap: 6px">
                        {{ item.name }}
                        <el-tag v-if="item.is_builtin" size="small" effect="plain" type="info">内置</el-tag>
                      </span>

                    </el-option>
                </el-select>
              </label>
              <div v-if="!form.id || justCreated" class="more-settings field-full">
                <el-button link type="primary" :aria-expanded="showOptions" @click="showOptions = !showOptions">
                  {{ showOptions ? "收起可选设置" : "关联需求、优先级和更多设置" }}
                </el-button>
              </div>
              <template v-if="(form.id && !justCreated) || showOptions">
                <label class="field">
                  <span class="field-label">所属模块</span>
                  <el-input v-model="form.module" placeholder="如 员工管理" />
                </label>
                <label class="field">
                  <span class="field-label">优先级</span>
                  <el-select v-model="form.priority" style="width: 100%">
                    <el-option label="P0（核心链路）" value="P0" />
                    <el-option label="P1（常用）" value="P1" />
                    <el-option label="P2（一般）" value="P2" />
                  </el-select>
                </label>
                <label class="field">
                  <span class="field-label">启用场景</span>
                  <el-switch v-model="form.enabled" active-text="启用" inactive-text="停用" />
                </label>
                <label class="field">
                  <span class="field-label">建议执行模式</span>
                  <el-select v-model="form.suggested_mode" clearable style="width: 100%" placeholder="未设置（默认冒烟）">
                    <el-option label="冒烟（关键路径快速验证）" value="smoke" />
                    <el-option label="回归（完整业务流程验证）" value="regression" />
                  </el-select>
                  <span class="muted" style="font-size: 12px; line-height: 1.5">
                    仅作为「执行」时的预填建议；执行模式是执行期策略，同一场景可被冒烟/回归套件分别引用
                  </span>
                </label>
                <label class="field">
                  <span class="field-label">所测需求</span>
                  <WebAssetSelect v-if="drawerVisible" :key="'req-' + form.id + '-' + form.project_id"
                    v-model="form.requirement_id" kind="requirement" :project="form.project_id" retain-missing
                    label="场景关联需求" :placeholder="form.project_id ? '可选，按标题、模块或 #编号查找' : '先选择所属项目'" />
                  <div class="muted" style="line-height: 1.5">改关联后，已通过的场景需重新审核。</div>
                </label>
                <label class="field field-full">
                  <span class="field-label">描述</span>
                  <el-input v-model="form.description" type="textarea" :rows="2" placeholder="这个场景验证什么业务结果（可选）" />
                </label>
              </template>
            </div>
          </details>

          <details v-if="form.id" :key="'source-' + form.id"
            :open="sourceExpanded" class="card"
            @toggle="sourceExpanded = ($event.target as HTMLDetailsElement).open">
            <summary class="card-title">来源与验证状态 · {{ form.source_type === 'manual' ? '手工场景' : '请核对依据和未确认项' }}</summary>
            <el-alert
              v-if="form.legacy_ai_unverified"
              type="warning"
              :closable="false"
              show-icon
              title="旧 AI 草稿：未验证。重新审核时必须人工确认定位器/断言/清理；疑似占位内容需先修改。"
              style="margin-bottom: 10px"
            />
            <div style="display: flex; gap: 8px; align-items: center; margin-bottom: 10px; flex-wrap: wrap">
              <div style="width: min(100%, 360px)">
                <WebAssetSelect v-if="drawerVisible && sourceExpanded" :key="form.id + '-' + form.project_id"
                  v-model="probeEnvId" kind="environment" :project="form.project_id ?? 0" :projects="projects"
                  :preferred="webId(route.query.check_env)" :auto-only="!!form.project_id" :disabled="probeLoading"
                  label="验证定位器的环境" placeholder="选择执行环境" />
              </div>
              <el-button type="primary" plain :loading="probeLoading" :disabled="!form.id || !probeEnvId || dirty || editorBusy" @click="runProbe">
                验证定位器 / 探测页面
              </el-button>
              <span class="muted" style="font-size: 12px">探测不点击、不填写、不执行场景动作；页面加载仍可能发起请求。已验证状态来自真实浏览器。</span>
            </div>
            <el-descriptions :column="2" border size="small">
              <el-descriptions-item label="来源类型">{{ form.source_type === 'testcase_ai' ? '功能用例' : form.source_type === 'manual' ? '手工场景' : '智能生成' }}</el-descriptions-item>
              <el-descriptions-item label="来源需求">
                #{{ form.requirement_id ?? "-" }}
                <router-link v-if="sourceId(form.requirement_id)" class="el-link el-link--primary" :to="{ path: '/requirements', query: { requirement_id: sourceId(form.requirement_id) } }">打开当前需求</router-link>
              </el-descriptions-item>
              <el-descriptions-item label="来源测试点">
                #{{ form.source_test_point_id ?? "-" }}
                <router-link v-if="sourceId(form.source_test_point_id)" class="el-link el-link--primary" :to="{ path: '/testpoints', query: { testpoint_id: sourceId(form.source_test_point_id) } }">打开当前测试点</router-link>
              </el-descriptions-item>
              <el-descriptions-item label="来源功能用例">
                #{{ form.source_test_case_id ?? "-" }}
                <router-link v-if="sourceId(form.source_test_case_id)" class="el-link el-link--primary" :to="{ path: '/testcases', query: { case_id: sourceId(form.source_test_case_id) } }">打开当前用例</router-link>
              </el-descriptions-item>
              <el-descriptions-item label="生成时版本">v{{ form.source_case_version ?? "-" }}</el-descriptions-item>
              <el-descriptions-item label="来源已删除">
                {{ (form.source_meta as any)?.source_snapshot?.test_case_status === "deleted" ? "是" : "否/未知" }}
              </el-descriptions-item>
              <el-descriptions-item label="定位器">{{ verificationLabel(form.verification.locator?.state) }}</el-descriptions-item>
              <el-descriptions-item label="断言">{{ verificationLabel(form.verification.assertion?.state) }}</el-descriptions-item>
              <el-descriptions-item label="清理">{{ verificationLabel(form.verification.cleanup?.state) }}</el-descriptions-item>
              <el-descriptions-item label="导航">{{ verificationLabel(form.verification.navigation?.state) }}</el-descriptions-item>
            </el-descriptions>
            <div v-if="((form.source_meta as any)?.uncertainties || []).length" style="margin-top: 8px">
              <div class="muted" style="font-size: 12px">未确认项：</div>
              <div v-for="item in (form.source_meta as any).uncertainties" :key="item" style="font-size: 12px; line-height: 1.8">· {{ item }}</div>
            </div>
            <div v-if="((form.source_meta as any)?.risk_notes || []).length" style="margin-top: 8px">
              <div class="muted" style="font-size: 12px">风险提示：</div>
              <div v-for="item in (form.source_meta as any).risk_notes" :key="item" style="font-size: 12px; line-height: 1.8">· {{ item }}</div>
            </div>
            <div class="muted" style="font-size: 12px; margin-top: 6px">
              「已人工确认」不等于「已验证」。可使用上方探测验证定位器；业务动作和断言需执行后查看报告。来源链接打开当前资产，内容可能与生成时版本不同。
            </div>
          </details>

          <section v-if="!form.id && !form.steps.length" class="card starter">
            <h3>添加第一个检查</h3>
            <p>打开指定路径，检查预期文字是否出现。保存前可以继续补充步骤。</p>
            <div class="starter-actions">
              <el-button type="primary" plain @click="startTextCheck">检查页面文字</el-button>
              <el-button @click="addStep('steps'); focusStep(0)">＋ 添加步骤</el-button>
            </div>
          </section>
          <section v-else-if="textCheck && form.steps[1]?.target" class="card starter">
            <div class="section-head">
              <h3>检查页面文字</h3>
              <el-button link type="primary" @click="expandTextCheck">编辑完整步骤</el-button>
            </div>
            <div class="info-grid">
              <label class="field">
                <span>1. 打开页面</span>
                <el-input v-model="form.steps[0].url" aria-label="页面路径" placeholder="如 /orders" />
                <span class="muted">路径以 / 开头，运行时使用所选环境的网址。</span>
              </label>
              <label class="field">
                <span>2. 检查可见文字</span>
                <el-input v-model="form.steps[1].target.name" aria-label="可见文字" placeholder="如 订单列表" />
                <span class="muted">填写页面上应完整显示的一段文字。</span>
              </label>
            </div>
          </section>
          <section v-else class="card">
            <div class="section-head">
              <div>
                <h3 class="card-title" style="margin: 0">测试步骤</h3>
                <p class="section-desc" v-if="queueIndex >= 0">核对实际操作与预期结果。修改后先保存，再确认审核。</p>
                <details v-else class="step-help">
                  <summary>等待条件和变量示例</summary>
                  <p class="section-desc">
                    步骤按顺序执行。遇到异步数据，可先添加「等待元素出现」。
                    <code>${uuid}</code> <code>${date:today}</code> <code>${rand:6}</code> 在同一场景内复用同一结果。
                    <code>${seq}</code> 每次出现自增。还可使用 <code>${timestamp}</code> 和 <code>${chain_timestamp}</code>。
                  </p>
                </details>
              </div>
              <div class="step-actions">
                <el-button plain @click="expandAllSteps(true)">展开全部</el-button>
                <el-button plain @click="expandAllSteps(false)">收起全部</el-button>
                <el-button type="primary" plain @click="addStep('steps')">＋ 添加步骤</el-button>
              </div>
            </div>

            <template v-if="form.steps.length">
              <E2EStepCard
                v-for="(step, index) in form.steps"
                :data-step="index"
                :key="index"
                :step="step"
                :index="index"
                :total="form.steps.length"
                :available-vars="scenarioVars"
                :expanded="!!step._expanded"
                group="steps"
                draggable
                @toggle="step._expanded = !step._expanded"
                @copy="copyStep"
                @remove="removeStep"
                @move="moveStep"
                @drag="dragStep"
              />
            </template>
            <el-empty v-else description="还没有步骤——点「添加步骤」开始（至少一步操作 + 一步验证）" :image-size="60" />
          </section>

          <section class="card cleanup-card">
            <div class="section-head clickable" @click="cleanupOpen = !cleanupOpen">
              <div>
                <h3 class="card-title" style="margin: 0">
                  测试后清理
                  <el-tag size="small" type="info" effect="plain" style="margin-left: 8px">{{ form.cleanup_steps.length }} 步</el-tag>
                  <el-tag v-if="cleanupIncomplete" size="small" type="danger" effect="light" style="margin-left: 6px">
                    {{ cleanupIncomplete }} 步待完善
                  </el-tag>
                </h3>
                <p class="section-desc">
                  场景执行完成后自动执行，删除本次产生的测试数据；会修改数据的场景<b>必须</b>配置；
                  清理结果与主流程分开记录，清理失败不会改变场景本身的判定。
                </p>
              </div>
              <el-icon class="chevron" :class="{ rotated: cleanupOpen }"><ArrowDown /></el-icon>
            </div>

            <div v-if="cleanupOpen">
              <E2EStepCard
                v-for="(step, index) in form.cleanup_steps"
                :data-cleanup="index"
                :key="index"
                :step="step"
                :index="index"
                :total="form.cleanup_steps.length"
                :available-vars="scenarioVars"
                :expanded="!!step._expanded"
                group="cleanup"
                draggable
                @toggle="step._expanded = !step._expanded"
                @copy="copyStep"
                @remove="removeStep"
                @move="moveStep"
                @drag="dragStep"
              />
              <el-button size="small" plain @click="addStep('cleanup')">＋ 添加清理步骤</el-button>
            </div>
          </section>

          <el-alert
            v-if="validateErrors.length"
            type="error"
            :closable="false"
            style="margin-bottom: 12px"
            title="结构校验未通过"
          >
            <div v-for="error in validateErrors" :key="error" style="font-size: 12px">{{ error }}</div>
          </el-alert>
        </div>

        <div v-if="saveConflict && editingRow" class="field-error" role="alert">
          场景已变化，未覆盖新版本，输入已保留。
          <router-link :to="{path:'/e2e/scenarios',query:{project_id:editingRow.project_id ?? -1,scenario_id:editingRow.id}}" target="_blank" rel="noopener">在新页核对当前版本</router-link>
        </div>
        <div v-else-if="stepIssue" class="field-error step-issue" role="alert">
          <span>{{ stepIssue.location }} · {{ stepIssue.message }}</span>
          <el-button type="primary" link @click="focusStep(stepIssue.index,stepIssue.cleanup,stepIssue.child,stepIssue.field)">定位问题</el-button>
        </div>
        <div v-else-if="fieldError" class="field-error" role="alert">{{ fieldError }}</div>
        <div v-else-if="checkedSteps" class="field-success" role="status">步骤校验通过</div>
        <div v-else-if="justCreated && !dirty" class="field-success" role="status">
          {{ form.reviewStatus === "approved" ? "已审核通过，可以选择环境试运行。" :
            form.enabled ? "已保存草稿，核对步骤后可通过审核。" : "已保存草稿，启用场景后可审核。" }}
        </div>
        <div class="editor-footer">
          <span class="footer-tip">{{ !form.id ? "保存为草稿后，可以在这里继续审核。" :
            form.reviewStatus === "approved" ? "修改后保存会生成新版本，需重新审核。" : "审核前请核对步骤和预期结果。" }}</span>
          <span class="spacer" />
          <el-button @click="requestClose">取消</el-button>
          <el-button :disabled="editorBusy || !!stepIssue" :loading="checking" @click="checkValidate">校验场景</el-button>
          <el-tooltip :disabled="dirty" content="没有修改，无需保存" placement="top">
            <span>
              <el-button type="primary" :loading="saving" :disabled="!dirty || editorBusy || saveConflict || !!stepIssue" @click="save">保存场景</el-button>
            </span>
          </el-tooltip>
          <el-button v-if="editingRow && (form.reviewStatus !== 'approved' || isAiScenarioRow(editingRow))"
            type="success" :disabled="editorBusy || dirty || !form.enabled || saveConflict || !!stepIssue" @click="approve(editingRow)">
            {{ form.reviewStatus === 'approved' ? '复核来源' : queueIndex >= 0 && queueIndex + 1 < queue.length ? '审核并继续' : '通过审核' }}
          </el-button>
          <el-button v-if="editingRow && form.reviewStatus === 'approved' && queueIndex < 0"
            type="primary" :disabled="editorBusy || dirty || !form.enabled || saveConflict || !!stepIssue" @click="openExecute(editingRow)">试运行</el-button>
        </div>
      </div>
    </el-drawer>

    <el-drawer v-model="historyVisible" :title="`版本历史 · ${historyName}`" size="560px">
      <div v-loading="historyLoading">
        <div class="muted" style="margin-bottom: 10px; font-size: 12px">
          共 {{ historyItems.length }} 个版本 · 当前 v{{ historyCurrent }}；展开可查看该版本的关键字段快照
        </div>
        <el-collapse v-if="historyItems.length">
          <el-collapse-item v-for="item in historyItems" :key="item.id" :name="item.id">
            <template #title>
              <span style="font-weight: 600; margin-right: 8px">v{{ item.version }}</span>
              <el-tag size="small" type="info">{{ changeSourceLabel(item.change_source) }}</el-tag>
              <el-tag v-if="item.version === historyCurrent" size="small" type="success" style="margin: 0 8px">当前</el-tag>
              <span class="muted">{{ formatTime(item.created_at) }}</span>
            </template>
            <div style="font-size: 12px; line-height: 1.9">
              <div v-if="item.reason" class="muted" style="margin-bottom: 8px"><b>说明：</b>{{ item.reason }}</div>
              <el-descriptions :column="2" size="small" border>
                <el-descriptions-item label="场景名">{{ snapshotField(item, "name") }}</el-descriptions-item>
                <el-descriptions-item label="编号">{{ snapshotField(item, "code") }}</el-descriptions-item>
                <el-descriptions-item label="步骤数">{{ stepsCount(item) }}</el-descriptions-item>
                <el-descriptions-item label="所属项目">{{ snapshotProject(item) }}</el-descriptions-item>
                <el-descriptions-item label="启用">{{ snapshotField(item, "enabled") === "true" ? "是" : "否" }}</el-descriptions-item>
                <el-descriptions-item label="会修改数据">{{ snapshotField(item, "requires_write") === "true" ? "是（需沙箱）" : "否" }}</el-descriptions-item>
              </el-descriptions>
            </div>
          </el-collapse-item>
        </el-collapse>
        <el-empty v-else-if="!historyLoading" description="暂无版本记录" :image-size="60" />
      </div>
    </el-drawer>
  </div>
</template>

<script setup lang="ts">
import ReviewReturn from "@/components/ReviewReturn.vue";
import LocatorPreview from "@/components/LocatorPreview.vue";
import { patchedSteps,forgetPreview,repairPersisted } from "@/utils/failureTriage";
import type { Repair } from "@/api/failureTriage";
import { computed, nextTick, reactive, ref, watch } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";
import { ArrowDown, Search } from "@element-plus/icons-vue";
import E2EGuide from "@/components/E2EGuide.vue";
import { matchesAsset, useWebAssetLink } from "@/composables/useWebAssetLink";
import { useAssetList } from "@/composables/useAssetList";
import WebDraftDialog from "@/components/WebDraftDialog.vue";
import WebBulkReview from "@/components/WebBulkReview.vue";
import E2EStepCard from "@/components/E2EStepCard.vue";
import AssetOwnershipReview from "@/components/AssetOwnershipReview.vue";
import ProjectFilter from "@/components/ProjectFilter.vue";
import WebAssetSelect from "@/components/WebAssetSelect.vue";
import WebRunPreview from "@/components/WebRunPreview.vue";
import { useNarrowLayout } from "@/composables/useNarrowLayout";
import { editableFailure, matchesFailureSource, starterField, type FailurePosition } from "@/utils/webRunEvidence";
import { suiteQueue, suiteRunLocation, webId } from "@/utils/webSuite";
import { onBeforeRouteLeave, onBeforeRouteUpdate, useRoute, useRouter } from "vue-router";
import {
  type E2EDraftSaved,
  type E2ESuiteChoice,
  type E2EScenario,
  type E2EScenarioRow,
  type E2EStep,
  approveE2eScenario,
  cloneE2eScenario,
  createE2eRun,
  createE2eScenario,
  deleteE2eScenario,
  e2eRunStats,
  getE2eScenario,
  getE2eRun,
  e2eRunSteps,
  getE2eSuite,
  probeE2eScenario,
  type E2EProbeResult,
  listE2eScenarios,
  rejectE2eScenario,
  scenarioHistory,
  updateE2eScenario,
  validateE2eScenario,
} from "@/api/e2e";
import type { Project } from "@/api/projects";
import { getRequirement } from "@/api/requirements";
import { e2eActionLabel } from "@/utils/labels";
import { isAllProjects as isAllProjectScope, patchQuery, projectNameOf, queryEquals } from "@/utils/projectScope";
import { type E2EStepRow, e2eStepComplete, firstStepFieldIssue, hydrateE2EStep, makeE2EStep } from "@/utils/e2eSteps";

const router = useRouter();
const route = useRoute();
function sourceId(value: unknown): number | null {
  const id = typeof value === "number" ? value : typeof value === "string" && /^[1-9]\d*$/.test(value) ? Number(value) : NaN;
  return Number.isSafeInteger(id) && id > 0 ? id : null;
}
// docs/plans/51 §2.1：Web UI 场景列表无 project_id 时默认「全部项目」（0），由 ProjectFilter 的 default-scope 对齐
const projectId = ref<number | null>(null);
const projects = ref<Project[]>([]);
const isAllProjects = computed(() => isAllProjectScope(projectId.value));
const scopeLabel = computed(() => projectNameOf(projectId.value, projects.value));
const emptyText = computed(() => {
  if (hasActiveFilters.value) return `当前筛选条件下没有测试场景（范围：${scopeLabel.value}）`;
  return `「${scopeLabel.value}」下还没有测试场景——可以手动编写，或用「智能发现」从源码自动找`;
});
/** 0032：需求追溯深链筛选（?requirement_id=N，来自需求详情的「衍生 Web 场景」跳转） */
const reqFilter = ref<number | null>(sourceId(route.query.requirement_id));
const sourceCase = computed(() => sourceId(route.query.source_test_case_id));
const reqFilterTitle = ref("");
const executeVisible = ref(false);
const executing = ref(false);
const narrow = useNarrowLayout(1100);
const trialPreview = ref<InstanceType<typeof WebRunPreview>>();
const trialKey = ref<string | null>(null);
const trialEnvironment = ref<E2ESuiteChoice>();
watch(executeVisible, visible => { if (!visible) trialKey.value = null; });
const executeForm = reactive({ scenario_id: 0, project_id: null as number | null, name: "", version: 1, environment_id: null as number | null, headless: true, execution_mode: "smoke" });
const saving = ref(false);
const drawerVisible = ref(false);
/** query 参数归一为字符串（数组取首项；缺省/非字符串 → 空串）。 */
function rawQueryString(raw: unknown): string {
  if (Array.isArray(raw)) return raw.length ? String(raw[0]) : "";
  return typeof raw === "string" ? raw : "";
}

/**
 * 方案 63 §5：review_status 白名单 draft/approved → 对应筛选；缺省/空/非法（含 all）→ 空串（全部）。
 * 无 query 时默认仍为全部，不改页面既有默认筛选。
 */
function reviewStatusFromQuery(raw: unknown): string {
  const value = rawQueryString(raw);
  return value === "draft" || value === "approved" ? value : "";
}

/** 只 patch 本页管理的 query 参数，保留 URL 上其他参数（深链不丢参）。 */
function applyQueryPatch(patch: Record<string, string | null>) {
  const next = patchQuery(route.query as Record<string, unknown>, patch);
  if (queryEquals(route.query, next)) return;
  router.replace({ query: next });
}

const reviewFilter = ref(reviewStatusFromQuery(route.query.review_status));
const pendingReview = ref(0);
const statsLoaded = ref(false);
const { keyword, applied, page, size, total, loading, listError, items, load, search, clearSearch, changePage, changeScope }
  = useAssetList(projectId, listE2eScenarios, () => ({
    review_status: reviewFilter.value || undefined,
    requirement_id: reqFilter.value || undefined,
    source_test_case_id: sourceCase.value || undefined,
  }));
function sourceTitle(row: E2EScenarioRow) {
  switch (row.source_type) {
    case "testcase_ai": return "功能用例生成";
    case "source_scan": return "智能发现";
    case "requirement_ai": return "需求生成";
    default: return row.source === "ai" ? "AI 草稿" : "手工编写";
  }
}
/** 场景内已提取的变量名（来自所有断言步骤「提取为变量」），供步骤卡片做未定义提示与插入器 */
const scenarioVars = computed(() => {
  const names: string[] = [];
  for (const row of [...form.steps, ...form.cleanup_steps]) {
    if (row.extractAs && !names.includes(row.extractAs)) names.push(row.extractAs);
  }
  return names;
});

const hasActiveFilters = computed(() => !!(applied.value || reviewFilter.value || reqFilter.value || sourceCase.value));
function clearFilters() {
  keyword.value = "";
  reviewFilter.value = "";
  reqFilter.value = null;
  reqFilterTitle.value = "";
  // 清除列表条件时保留项目。来源由 URL 驱动，避免切回项目全量后重复读取。
  applyQueryPatch({ review_status: null, requirement_id: null, source_test_case_id: null });
  if (!sourceCase.value) void search();
}

/** 方案 63 §5：状态筛选变更时重置分页、同步 URL 并重查（清空 = 移除 review_status）。 */
function onReviewFilterChange() {
  page.value = 1;
  applyQueryPatch({ review_status: reviewFilter.value || null });
  load();
}
const historyVisible = ref(false);
const historyLoading = ref(false);
const historyName = ref("");
const historyCurrent = ref(0);

const selected = ref<E2EScenarioRow[]>([]);
const bulkAction = ref<"approve" | "reject">();
function onSelectionChange(rows: E2EScenarioRow[]) {
  selected.value = rows;
}
function reloadAfterReview() {
  bulkAction.value = undefined;
  selected.value = [];
  void load();
}

interface ScenarioHistoryItem {
  id: number;
  version: number;
  snapshot: Record<string, unknown>;
  change_source: string;
  reason: string;
  created_at: string | null;
}
const historyItems = ref<ScenarioHistoryItem[]>([]);
const probeVisible = ref(false);
const probeLoading = ref(false);
const probeResult = ref<E2EProbeResult | null>(null);
const probeEnvId = ref<number | null>(null);
const approveVisible = ref(false);
const approveBusy = ref(false);
const approveRow = ref<E2EScenario | null>(null);
const approveReason = ref("");
const approveAcks = reactive<Record<string, boolean>>({ locators: false, assertions: false, cleanup: false, navigation: false, legacy_unverified: false, source_chain: false, source_version: false });
const aiDialogVisible = ref(false);
const validateErrors = ref<string[]>([]);
const fieldError = ref("");
const saveConflict = ref(false);
const checkedSteps = ref(false);
const sourceExpanded = ref(false);
const createdId = ref<number>();
const checking = ref(false);
const textCheck = ref(false);
const showOptions = ref(false);
let validation = 0;
function resetEditorMode() {
  saveConflict.value = false;
  validation++;
  checking.value = false;
  checkedSteps.value = false;
  sourceExpanded.value = false;
  textCheck.value = false;
  showOptions.value = false;
  fieldError.value = "";
  validateErrors.value = [];
}
const cleanupOpen = ref(false);
const dirty = ref(false);

interface FormState {
  id: number;
  project_id: number | null;
  name: string;
  code: string;
  module: string;
  priority: string;
  description: string;
  preconditions: unknown[];
  steps: E2EStepRow[];
  cleanup_steps: E2EStepRow[];
  enabled: boolean;
  reviewStatus: string;
  requirement_id: number | null;
  suggested_mode: string | null;
  source_type: string;
  source_test_case_id: number | null;
  source_test_point_id: number | null;
  source_case_version: number | null;
  source_meta: Record<string, unknown>;
  verification: Record<string, { state: string; ack_required?: boolean }>;
  legacy_ai_unverified: boolean;
}

const emptyForm = (): FormState => ({
  id: 0,
  project_id: null,
  name: "",
  code: "",
  module: "",
  priority: "P1",
  description: "",
  preconditions: [],
  steps: [],
  cleanup_steps: [],
  enabled: true,
  reviewStatus: "draft",
  requirement_id: null,
  suggested_mode: null,
  source_type: "manual",
  source_test_case_id: null,
  source_test_point_id: null,
  source_case_version: null,
  source_meta: {},
  verification: {},
  legacy_ai_unverified: false,
});
const form = reactive<FormState>(emptyForm());
const stepIssue = computed(() => firstStepFieldIssue(form.steps,form.cleanup_steps));
const justCreated = computed(() => form.id === createdId.value);
const savedTextCheck = computed(() => {
  if ((!justCreated.value && !origin.value) || dirty.value || form.steps.length !== 2 || form.cleanup_steps.length) return;
  const [open, check] = form.steps;
  if (open.action === "navigate" && check.action === "assert_visible" && check.target?.type === "text"
    && check.target.exact && !check.scope && !check.when && !check.match) {
    return { url:open.url, text:check.target.name };
  }
});

let baseline = "";

const extractFrom: Record<string, "text" | "url" | "count" | "value"> = {
  assert_text: "text", assert_url: "url", assert_count: "count", assert_value: "value",
};
function serializeSteps(rows: E2EStepRow[]): E2EStep[] {
  const serializeLocator = (loc?: { type: string; role?: string; name?: string; value?: string; exact?: boolean }) =>
    loc && loc.type ? { type: loc.type, role: loc.role, name: loc.name, value: loc.value, exact: loc.exact } : undefined;
  return rows.map((row) => {
    const step: E2EStep = { action: row.action };
    if (row.action === "navigate") step.url = row.url;
    else if (row.action === "reload") {
      /* 无字段 */
    } else if (row.action === "assert_url") step.expected = String(row.expected ?? "");
    else if (row.action === "repeat") {
      // T2.2：固定次数循环（子步骤递归序列化；后端拒绝嵌套循环）
      step.times = row.times;
      step.steps = serializeSteps(row.steps ?? []);
    } else if (row.action === "check_table_row" || row.action === "click_table_row") {
      // T1.3：row = 行标志（必填）；target = 行内目标（check_table_row 可选 → 默认行内 checkbox）
      step.row = serializeLocator(row.row);
      const inner = serializeLocator(row.target);
      if (inner) step.target = inner;
    } else if (row.action === "select_modal_row") {
      // T1.3：target = 行标志（必填）；modal = 弹窗标志（可选）
      step.target = serializeLocator(row.target);
      const modal = serializeLocator(row.modal);
      if (modal) step.modal = modal;
    } else if (row.action === "check_all_visible") {
      // T1.3：target/scope 均可选
      const target = serializeLocator(row.target);
      if (target) step.target = target;
      if (row.scope?.type && row.scope.locator?.type) {
        step.scope = {
          type: row.scope.type,
          locator: {
            type: row.scope.locator.type,
            role: row.scope.locator.role,
            name: row.scope.locator.name,
            value: row.scope.locator.value,
            exact: row.scope.locator.exact,
          },
        };
      }
    } else {
      step.target = {
        type: row.target?.type ?? "role",
        role: row.target?.role,
        name: row.target?.name,
        value: row.target?.value,
        exact: row.target?.exact,
      };
      // T1.2：作用域与匹配策略（可选字段，未配置不落盘）
      if (row.scope?.type && row.scope.locator?.type) {
        step.scope = {
          type: row.scope.type,
          locator: {
            type: row.scope.locator.type,
            role: row.scope.locator.role,
            name: row.scope.locator.name,
            value: row.scope.locator.value,
            exact: row.scope.locator.exact,
          },
        };
      }
      if (row.match) step.match = row.match;
      if (row.match === "nth") step.index = row.index;
      // T2.1：条件执行（可选）
      if (row.when?.condition) {
        step.when = { condition: row.when.condition, count: row.when.count };
        const whenTarget = serializeLocator(row.when.target);
        if (whenTarget) step.when.target = whenTarget;
      }
      if (row.action === "fill" || row.action === "select_option") step.value = row.value ?? "";
      if (row.action === "wait_for" && row.state !== undefined) step.state = row.state;
      if (row.action === "assert_text") step.expected = String(row.expected ?? "");
      if (row.action === "assert_count") step.expected = row.expectedCount;
      // 阶段一 T2（2026-12-11）：assert_value 的 expected/exact 与提取必须落盘（此前序列化遗漏 → 保存丢失）；
      // assert_text 的 exact（精确/包含切换）同样保留，避免重开场景后语义漂移。
      if (row.action === "assert_value") step.expected = String(row.expected ?? "");
      if ((row.action === "assert_text" || row.action === "assert_value") && row.exact !== undefined) {
        step.exact = row.exact;
      }
    }
    // 所有支持提取的断言共用此处，网址断言没有目标定位器。
    const from = extractFrom[row.action];
    const name = row.extractAs?.trim();
    if (from && name) step.extract = { from, as: name };
    return step;
  });
}

function formSteps() {
  // 两字段表单只改地址和文字。重新打开时不要把完整编辑器的空定位字段写回原记录。
  const original = editingRow.value;
  if (textCheck.value && original && origin.value && starterField(original,origin.value)) {
    const [go, check] = original.steps;
    return [{...go,url:form.steps[0].url}, {...check,target:{...check.target!,name:form.steps[1].target?.name}}];
  }
  return serializeSteps(form.steps);
}

function currentSnapshot() {
  return JSON.stringify({
    project_id: form.project_id,
    name: form.name,
    code: form.code,
    module: form.module,
    priority: form.priority,
    description: form.description,
    enabled: form.enabled,
    requirement_id: form.requirement_id,
    suggested_mode: form.suggested_mode,
    preconditions: form.preconditions,
    steps: serializeSteps(form.steps),
    cleanup_steps: serializeSteps(form.cleanup_steps),
  });
}

function captureBaseline() {
  baseline = currentSnapshot();
  dirty.value = false;
}

watch(currentSnapshot, (snapshot) => {
  if (!drawerVisible.value || baseline === "") return;
  dirty.value = snapshot !== baseline;
  checkedSteps.value = false;
  fieldError.value = "";
  validateErrors.value = [];
  validation++;
  checking.value = false;
});

const editingRow = ref<E2EScenario>();
const editorBody = ref<HTMLElement>();
const repairPatch=ref<Repair>();
const repairSaved=ref<"target"|"other"|null>(null);
const repairSnapshot=ref("");
const repairUnchanged=computed(()=>!!repairPatch.value && repairSnapshot.value===currentSnapshot());
function applyRepair(ticket:Repair){
  const original=editingRow.value;
  if(!original || dirty.value || editorBusy.value || !patchedSteps(original,ticket) || form.id!==original.id)return;
  const step=form.steps[ticket.step_index];
  if(!step || step.action!==ticket.action)return;
  step.target={...ticket.target};
  repairPatch.value=ticket;
  repairSnapshot.value=currentSnapshot();
  void focusStep(ticket.step_index);
}
function undoRepair(){
  const ticket=repairPatch.value;
  if(!ticket || !repairUnchanged.value || !editingRow.value || editorBusy.value)return;
  form.steps[ticket.step_index].target=hydrateE2EStep(editingRow.value.steps[ticket.step_index]).target;
  repairPatch.value=undefined;
  repairSnapshot.value="";
}
const origin = ref<FailurePosition>();
const staleScene = ref(false);
const trialOrigin = computed(() => origin.value && origin.value.sceneId === executeForm.scenario_id &&
  origin.value.project === executeForm.project_id ? origin.value : undefined);
const backToFailure = computed(() => {
  const id = webId(route.query.from_run), scene = webId(route.query.scenario_id), step = webId(route.query.step_result);
  if (!id || !scene || !step || !projectId.value || route.query.project_id !== String(projectId.value)) return;
  return {path:"/e2e/runs",query:{id,scenario_id:scene,step_result:step,project_id:projectId.value}};
});
function openLatest() {
  const { from_run, step_result, ...query } = route.query;
  void router.replace({query});
}

const queue = ref<ReturnType<typeof suiteQueue>>([]);
const suiteName = ref("");
const { linkLoading:switching, linkError, canRetryLink, openLink, clearLink, cancelLink } = useWebAssetLink({
  project:projectId, key:"scenario_id", label:"测试场景", related:["review_suite","repair","from_run","step_result"],
  async read(id, scope, config) {
    staleScene.value = false;
    if (route.query.from_run !== undefined || route.query.step_result !== undefined) {
      if (route.query.review_suite !== undefined || route.query.repair !== undefined || !backToFailure.value) return;
      const { id: runId, step_result } = backToFailure.value.query;
      const record = {silent: true, signal:config.signal};
      const [run, results, row] = await Promise.all([
        getE2eRun(runId, record), e2eRunSteps(runId, record), getE2eScenario(id, config),
      ]);
      if (run.id !== runId || results.run_id !== runId || (run.project_id ?? -1) !== scope ||
          !matchesAsset(row,id,scope)) return;
      const position = editableFailure(run,results.items,step_result);
      if (!position || position.sceneId !== id) return {row, invalid:true};
      return {row, position};
    }
    const suiteId = webId(route.query.review_suite);
    if (!suiteId && route.query.review_suite !== undefined) return;
    // 历史未归属套件可以引用不同项目的场景。仍需核对套件归属和实际成员。
    const scenarioScope = suiteId && scope === -1 ? 0 : scope;
    const [row, suite] = await Promise.all([
      getE2eScenario(id, scenarioScope === scope ? config : {...config,params:{}}),
      suiteId ? getE2eSuite(suiteId, config) : null,
    ]);
    if (!matchesAsset(row, id, scenarioScope)) return;
    const entries = suite ? suiteQueue(suite) : [];
    if (suite && (!matchesAsset(suite, suiteId!, scope) || !entries.some(item => item.id === id) ||
        (suite.project_id !== null && suite.project_id !== row.project_id))) return;
    return {row, entries, name:suite?.name || ""};
  },
  open(item) {
    const {row} = item;
    const position = "position" in item ? item.position : undefined;
    if ("invalid" in item || (position && !matchesFailureSource(position,row))) {
      cancelLink();
      drawerVisible.value = false;
      staleScene.value = !!position;
      linkError.value = position && position.version !== row.current_version
        ? "场景版本已变。报告使用 v" + position.version + "，当前为 v" + row.current_version + "。请重新核对，未定位旧步骤。"
        : "原报告与当前步骤无法一一对应，未自动定位。请返回原报告核对证据。";
      return;
    }
    suiteName.value = item.name || "";
    queue.value = item.entries || [];
    openEdit(row,position);
  },
  close() { drawerVisible.value = false; },
});
const queueIndex = computed(() => queue.value.findIndex(item => item.id === form.id));
const editorBusy = computed(() => saving.value || switching.value || approveBusy.value || probeLoading.value || checking.value);
const assertionCount = computed(() => form.steps.flatMap(row => row.action === "repeat" ? row.steps ?? [] : [row])
  .filter(step => step.action.startsWith("assert_")).length);

function locateOrigin() {
  const target = origin.value;
  if (!target || !editingRow.value || dirty.value || !drawerVisible.value || !matchesFailureSource(target,editingRow.value)) return;
  const field = textCheck.value && starterField(editingRow.value,target);
  if (field && fieldError.value === "") focusField(field);
  else void focusStep(target.index,target.cleanup,target.child);
}
async function focusStep(index: number, cleanup = false, child?: number, field?: string) {
  const step = (cleanup ? form.cleanup_steps : form.steps)[index];
  if (!step) return;
  if (cleanup) cleanupOpen.value = true;
  step._expanded = true;
  if (child !== undefined) {
    const sub = step.steps?.[child];
    if (!sub) return;
    sub._expanded = true;
  }
  await nextTick();
  const selector = "[data-" + (cleanup ? "cleanup" : "step") + "='" + index + "']" +
    (child === undefined ? "" : " [data-substep='" + child + "']");
  const el = editorBody.value?.querySelector<HTMLElement>(selector);
  const input = field ? el?.querySelector<HTMLElement>(`input[aria-label="${field}"]`)
    : el?.querySelector<HTMLElement>("input:not([disabled])");
  (field && input ? input : el)?.scrollIntoView({ block: field ? "center" : "start" });
  input?.focus({ preventScroll: true });
}
function focusField(label: string, message = "") {
  fieldError.value = message;
  void nextTick(() => {
    const input = editorBody.value?.querySelector<HTMLInputElement>('input[aria-label="' + label + '"]');
    if (!input) return;
    const section = input.closest("details");
    if (section) section.open = true;
    input.scrollIntoView({block:"center"});
    input.focus({preventScroll:true});
  });
  return false;
}
function startTextCheck() {
  if (form.id || form.steps.length) return;
  // 直接编辑正式的两步，展开时只切换界面，保留路径、文案和精确匹配方式。
  form.steps = [
    { ...makeE2EStep("navigate"), url:"" },
    { ...makeE2EStep("assert_visible"), target:{ type:"text", name:"", exact:true } },
  ];
  textCheck.value = true;
  focusField("页面路径");
}
function validStarter() {
  if (!textCheck.value) return true;
  const path = form.steps[0].url || "";
  if (!path.startsWith("/") || path.startsWith("//") || path.includes("\\") || path !== path.trim()) {
    return focusField("页面路径", "请填写以单个 / 开头的页面路径，如 /orders。");
  }
  if (!form.steps[1]?.target?.name?.trim()) return focusField("可见文字", "请填写要检查的文字。");
  return true;
}
function expandTextCheck() {
  textCheck.value = false;
  fieldError.value = "";
  void nextTick(() => {
    const first = editorBody.value?.querySelector<HTMLElement>("[data-step='0']");
    first?.scrollIntoView({block:"start"});
  });
}

function locateIncomplete() {
  const index = form.steps.findIndex(step => !e2eStepComplete(step));
  if (index >= 0) void focusStep(index);
  else void focusStep(form.cleanup_steps.findIndex(step => !e2eStepComplete(step)), true);
}
function addAssertion() {
  form.steps.push(makeE2EStep("assert_text"));
  void focusStep(form.steps.length - 1);
}
async function moveReview(delta: number) {
  const next = queue.value[queueIndex.value + delta];
  if (!next || editorBusy.value) return;
  await router.replace({ query: { ...route.query, scenario_id: next.id } });
}
function backToPlan() {
  return router.push(suiteRunLocation(route.query));
}
async function afterApproval(row: E2EScenario) {
  if (drawerVisible.value && form.id === row.id && !dirty.value) {
    if (queueIndex.value >= 0) {
      if (queueIndex.value + 1 < queue.value.length) await moveReview(1);
      else { await backToPlan(); return; }
    } else openEdit(row, origin.value);
  }
  await load();
}
const incompleteCount = computed(() => form.steps.filter((step) => !e2eStepComplete(step)).length);
const cleanupIncomplete = computed(() => form.cleanup_steps.filter((step) => step.action === "repeat" || !e2eStepComplete(step)).length);

function expandAllSteps(expanded: boolean) {
  for (const row of [...form.steps, ...form.cleanup_steps]) row._expanded = expanded;
}

function addStep(group: "steps" | "cleanup") {
  const step = makeE2EStep(group === "steps" ? "navigate" : "click");
  if (group === "steps") form.steps.push(step);
  else form.cleanup_steps.push(step);
  validateErrors.value = [];
}

function copyStep(group: "steps" | "cleanup", index: number) {
  const list = group === "steps" ? form.steps : form.cleanup_steps;
  const clone = JSON.parse(JSON.stringify(list[index])) as E2EStepRow;
  clone._expanded = true;
  list.splice(index + 1, 0, clone);
}

async function removeStep(group: "steps" | "cleanup", index: number) {
  const list = group === "steps" ? form.steps : form.cleanup_steps;
  const step = list[index];
  try {
    await ElMessageBox.confirm(`删除第 ${index + 1} 步「${e2eActionLabel(step.action)}」？`, "删除步骤", {
      type: "warning",
      confirmButtonText: "删除",
      cancelButtonText: "取消",
    });
  } catch {
    return;
  }
  list.splice(index, 1);
}

function moveStep(group: "steps" | "cleanup", index: number, delta: number) {
  const list = group === "steps" ? form.steps : form.cleanup_steps;
  const target = index + delta;
  if (target < 0 || target >= list.length) return;
  const [step] = list.splice(index, 1);
  list.splice(target, 0, step);
}

function dragStep(group: "steps" | "cleanup", from: number, to: number) {
  const list = group === "steps" ? form.steps : form.cleanup_steps;
  if (from === to || from < 0 || from >= list.length) return;
  const [step] = list.splice(from, 1);
  list.splice(to, 0, step);
}

// 统计独立读取，不阻塞列表。旧项目返回的待审数不能覆盖当前筛选。
watch([loading, listError], async (_, __, cleanup) => {
  statsLoaded.value = false;
  if (loading.value || listError.value || projectId.value === null) return;
  const ticket = new AbortController();
  cleanup(() => ticket.abort());
  try {
    const stats = await e2eRunStats(projectId.value, { silent: true, signal: ticket.signal });
    if (ticket.signal.aborted) return;
    pendingReview.value = stats.pending_review;
    statsLoaded.value = true;
  } catch { /* 保留可操作的列表 */ }
});

/** 跳智能发现：把当前项目上下文带给智能发现页（43 号 P1.4 深链接力）
 * ——否则切换项目后点「智能发现」会落在智能发现页的默认项目（列表第一个），
 * 用户在新项目下会看到"扫描被禁"，误以为功能坏了。 */
function goSource() {
  const query: Record<string, string> = {};
  if (projectId.value && projectId.value > 0) {
    query.project_id = String(projectId.value);
  }
  router.push({ path: "/e2e/source", query });
}

watch(projectId, (scope, previous) => {
  selected.value = [];
  statsLoaded.value = false;
  void changeScope();
  if (scope !== null && previous === null) initializePage();
});
watch(sourceCase, () => { void search(); });

function openCreate() {
  createdId.value = undefined;
  origin.value = undefined;
  resetEditorMode();
  cancelLink();
  linkError.value = "";
  editingRow.value = undefined;
  queue.value = [];
  Object.assign(form, emptyForm(), {
    // 43 号 P2：新建默认带入当前筛选项目；全部项目（0）下不推断归属，留空由用户明确选择
    project_id: projectId.value && projectId.value > 0 ? projectId.value : null,
    steps: [],
    cleanup_steps: [],
  });
  cleanupOpen.value = false;
  baseline = "";
  drawerVisible.value = true;
  probeEnvId.value = null;
  captureBaseline();
}

function openEdit(row: E2EScenario, source?: FailurePosition) {
  resetEditorMode();
  origin.value = source;
  const aligned = source && matchesFailureSource(source,row);
  textCheck.value = !!(aligned && starterField(row,source));
  cancelLink();
  linkError.value = "";
  repairPatch.value=undefined;
  repairSaved.value=null;
  repairSnapshot.value="";
  editingRow.value = row;
  if (webId(route.query.scenario_id) !== row.id) queue.value = [];
  Object.assign(form, emptyForm(), {
    id: row.id,
    project_id: row.project_id,
    name: row.name,
    code: row.code,
    module: row.module,
    priority: row.priority,
    description: row.description,
    preconditions: row.preconditions || [],
    steps: (row.steps || []).map((step) => hydrateE2EStep(step)),
    cleanup_steps: (row.cleanup_steps || []).map((step) => hydrateE2EStep(step)),
    enabled: row.enabled,
    reviewStatus: row.review_status,
    requirement_id: row.requirement_id ?? null,
    suggested_mode: row.suggested_mode ?? null,
    source_type: row.source_type || (row.source === "ai" ? "requirement_ai" : "manual"),
    source_test_case_id: row.source_test_case_id ?? null,
    source_test_point_id: row.source_test_point_id ?? null,
    source_case_version: row.source_case_version ?? null,
    source_meta: row.source_meta || {},
    verification: row.verification || {},
    legacy_ai_unverified: Boolean(row.legacy_ai_unverified),
  });
  cleanupOpen.value = false;
  showOptions.value = justCreated.value && (!!form.requirement_id || !form.enabled || !!form.module ||
    !!form.description || !!form.suggested_mode || form.priority !== "P1");
  sourceExpanded.value = !justCreated.value && ((!source && queueIndex.value < 0) || form.source_type !== "manual");
  drawerVisible.value = true;
  probeEnvId.value = null;
  captureBaseline();
  nextTick(() => { if (editorBody.value) editorBody.value.scrollTop = 0; });
}

function onEditorProjectChange() {
  probeEnvId.value = null;
  // 仅用户切换项目时清空关联；打开已有场景填充表单不能丢失已保存的需求。
  form.requirement_id = null;
}

async function confirmLeavingEditor(): Promise<boolean> {
  if (saving.value || approveBusy.value) return false;
  if (drawerVisible.value && dirty.value) {
    try {
      await ElMessageBox.confirm("有未保存的修改，确定离开编辑器？", "未保存的修改", {
        type: "warning",
        confirmButtonText: "离开",
        cancelButtonText: "继续编辑",
      });
    } catch {
      return false;
    }
  }
  return true;
}

onBeforeRouteLeave(confirmLeavingEditor);
onBeforeRouteUpdate((to, from) => {
  if (to.query.from_run !== from.query.from_run || to.query.step_result !== from.query.step_result ||
      to.query.scenario_id !== from.query.scenario_id || to.query.review_suite !== from.query.review_suite ||
      to.query.repair !== from.query.repair || to.query.project_id !== from.query.project_id)
    return confirmLeavingEditor();
});
async function beforeCloseEditor(done: () => void) {
  if (await confirmLeavingEditor()) done();
}
watch(drawerVisible, open => {
  if (open) return;
  validation++;
  origin.value = undefined;
  createdId.value = undefined;
  checking.value = false;
  queue.value = [];
  if (!canRetryLink.value) clearLink();
});

async function requestClose() {
  if (!(await confirmLeavingEditor())) return;
  drawerVisible.value = false;
}

async function checkValidate() {
  if (editorBusy.value || stepIssue.value || !validStarter()) return;
  const seq = ++validation;
  checking.value = true;
  try {
    const result = await validateE2eScenario({
      steps: formSteps(),
      cleanup_steps: serializeSteps(form.cleanup_steps),
    });
    if (seq !== validation || !drawerVisible.value) return;
    validateErrors.value = result.errors;
    checkedSteps.value = result.valid;
    if (!result.valid) {
      fieldError.value = result.errors[0] || "校验未通过，请核对步骤。";
      if (incompleteCount.value || cleanupIncomplete.value) locateIncomplete();
    }
  } catch {
    /* 已由全局拦截器提示 */
  } finally {
    if (seq === validation) checking.value = false;
  }
}

async function save() {
  if (editorBusy.value || !dirty.value || stepIssue.value || saveConflict.value) return;
  // docs/plans/51 §4.3：全部项目是浏览范围不是写入归属——新建场景必须先明确所属项目
  if (!form.id && isAllProjects.value && form.project_id === null) {
    ElMessage.warning(
      "当前为「全部项目」：请先在上方选择「所属项目」，明确新场景归属后再保存（本次未保存，也未发出任何写入请求）",
    );
    return;
  }
  if (!form.name.trim()) return focusField("场景名", "请填写场景名。");
  if (!form.code.trim()) return focusField("场景编号", "请填写场景编号，项目内不能重复。");
  if (!validStarter()) return;
  if (!form.steps.length) {
    fieldError.value = "请先检查页面文字或添加一个步骤。";
    editorBody.value?.querySelector(".starter")?.scrollIntoView({block:"center"});
    return;
  }
  saving.value = true;
  try {
    const payload = {
      project_id: form.project_id,
      name: form.name,
      code: form.code,
      module: form.module,
      priority: form.priority,
      description: form.description,
      preconditions: form.preconditions,
      steps: formSteps(),
      cleanup_steps: serializeSteps(form.cleanup_steps),
      enabled: form.enabled,
      requirement_id: form.requirement_id,
      suggested_mode: form.suggested_mode,
    };
    if (form.id) {
      // 仅带入定位器时，直接用执行所对应的原始步骤替换目标。避免表单序列化改动其他字段。
      const patch=repairPatch.value;
      const repaired=patch && editingRow.value && repairUnchanged.value ? patchedSteps(editingRow.value,patch) : null;
      if(patch && repairUnchanged.value && !repaired){ElMessage.warning("步骤已变化，请重新核对定位器。");return;}
      const changes=repaired ? {name:form.name,code:form.code,steps:repaired} : payload;
      const saved = await updateE2eScenario(form.id, {
        ...changes, expected_version: editingRow.value?.current_version, expected_updated_at: editingRow.value?.updated_at,
      }, {silent:true});
      if (!justCreated.value && !origin.value) ElMessage.success("已保存");
      if (queueIndex.value >= 0 || route.query.scenario_id || justCreated.value) {
        openEdit(saved, origin.value);
        if(patch){
          repairSaved.value=repairPersisted(saved,patch)?"target":"other";
          try{forgetPreview(sessionStorage,patch);}catch{/* 已保存的版本不再允许带入旧建议 */}
        }
        await load();
        return;
      }
    } else {
      const saved = await createE2eScenario(payload, {silent:true});
      createdId.value = saved.id;
      openEdit(saved);
      await load();
      return;
    }
    captureBaseline();
    drawerVisible.value = false;
    await load();
  } catch (err) {
    if (!dirty.value) return;
    const response = (err as {response?: {status?: number; data?: {detail?:unknown}}})?.response;
    const detail = response?.data?.detail;
    const status = response?.status ?? 0;
    saveConflict.value = !!form.id && status === 409 && typeof detail === "string" && detail.includes("场景已变化");
    const message = typeof detail === "object" && detail && "message" in detail ? detail.message : undefined;
    const errors = typeof detail === "object" && detail && "errors" in detail ? detail.errors : undefined;
    const rejected = status >= 400 && status < 500;
    validateErrors.value = rejected && Array.isArray(errors) ? errors.filter(e => typeof e === "string" && e.trim()) : [];
    fieldError.value = "输入已保留。" + (rejected
      ? validateErrors.value[0] || (typeof detail === "string" && detail) ||
        (typeof message === "string" && message) || "提交内容未通过校验，请核对场景和步骤。"
      : "保存结果未确认，请核对后重试。");
  } finally {
    saving.value = false;
  }
}

async function draftSaved(result: E2EDraftSaved) {
  aiDialogVisible.value = false;
  const sameProject = projectId.value === result.project_id;
  await router.push({ path: "/e2e/scenarios", query: { project_id: result.project_id, scenario_id: result.scenario_ids[0] } });
  if (sameProject) await load();
}

/** 单场景试运行默认无头，仅本次可选有头调试。 */
async function openExecute(row: E2EScenario) {
  if (!row.enabled || row.review_status !== "approved") {
    ElMessage.warning("请先通过审核并启用场景");
    return;
  }
  executeForm.scenario_id = row.id;
  executeForm.project_id = row.project_id;
  executeForm.name = row.name;
  executeForm.version = row.current_version;
  executeForm.headless = true; // 每次打开默认无头
  executeForm.execution_mode = row.suggested_mode || "smoke"; // 0035：资产建议模式仅作预填
  if (trialOrigin.value && ["smoke","regression"].includes(trialOrigin.value.mode)) {
    executeForm.execution_mode = trialOrigin.value.mode;
  }
  trialKey.value = null;
  trialEnvironment.value = undefined;
  executeForm.environment_id = null;
  executeVisible.value = true;
}

async function reviewTrial(id: number) {
  if (executing.value || id !== executeForm.scenario_id) return;
  executing.value = true;
  try {
    const row = await getE2eScenario(id);
    if (!executeVisible.value || id !== executeForm.scenario_id || route.path !== "/e2e/scenarios") return;
    executeVisible.value = false;
    void load();
    openEdit(row);
  } catch {
    ElMessage.warning("未能读取最新场景，请重试");
  } finally {
    executing.value = false;
  }
}

async function executeScenario() {
  const { scenario_id, environment_id, project_id, execution_mode, headless } = executeForm;
  const env = trialEnvironment.value;
  const key = trialKey.value;
  if (!key || executing.value || !environment_id || env?.id !== environment_id || !env.enabled) return;
  executing.value = true;
  try {
    // 预检与提交由服务端对同一份场景步骤、版本和环境复核，无需重读整个环境列表。
    const result = await createE2eRun({
      scenario_ids: [scenario_id], environment_id, config: { headless }, execution_mode, preflight_key: key,
    });
    if (!executeVisible.value || scenario_id !== executeForm.scenario_id || route.path !== "/e2e/scenarios") {
      ElMessage.success(`已创建单场景执行 #${result.run_id}，可在执行记录查看`);
      return;
    }
    executeVisible.value = false;
    router.push({ path: "/e2e/runs", query: {
      id: result.run_id, project_id: project_id ?? env.project_id ?? -1,
    } });
  } catch (err) {
    if (executeVisible.value) trialPreview.value?.invalidate(err);
  } finally {
    executing.value = false;
  }
}

function isAiScenarioRow(row: E2EScenario) {
  return row.source === "ai" || ["requirement_ai", "testcase_ai", "source_scan"].includes(row.source_type || "") || Boolean(row.legacy_ai_unverified);
}

async function runProbe() {
  if (!form.id) {
    ElMessage.warning("请先保存场景，再验证定位器");
    return;
  }
  if (dirty.value) return;
  if (!probeEnvId.value) {
    ElMessage.warning("请选择执行环境");
    return;
  }
  probeLoading.value = true;
  probeResult.value = null;
  probeVisible.value = true;
  try {
    const id = form.id;
    const version = editingRow.value?.current_version;
    probeResult.value = await probeE2eScenario(id, probeEnvId.value);
    const fresh = await getE2eScenario(id);
    if (id !== form.id || fresh.current_version !== version || dirty.value || !drawerVisible.value) return;
    if (JSON.stringify(fresh.steps) !== JSON.stringify(editingRow.value?.steps) ||
        JSON.stringify(fresh.cleanup_steps) !== JSON.stringify(editingRow.value?.cleanup_steps)) {
      ElMessage.warning("探测时场景已变化，请重新打开核对。");
      return;
    }
    editingRow.value = fresh;
    form.verification = fresh.verification || {};
    form.source_meta = fresh.source_meta || {};
    form.source_type = fresh.source_type || form.source_type;
    form.legacy_ai_unverified = Boolean(fresh.legacy_ai_unverified);
    await load();
    if (probeResult.value.status === "PASSED") {
      ElMessage.success("探测完成：定位器全部已验证");
    } else {
      ElMessage.warning("探测完成：存在未找到/多匹配/低置信定位器，请查看结果");
    }
  } catch {
    probeVisible.value = false;
  } finally {
    probeLoading.value = false;
  }
}

function probeStatusLabel(status?: string) {
  const map: Record<string, string> = {
    verified: "已验证",
    not_found: "未找到",
    multiple: "匹配多个",
    low_confidence: "低置信",
  };
  return map[status || ""] || "未验证";
}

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

async function approve(row: E2EScenario) {
  if (approveBusy.value || (drawerVisible.value && dirty.value)) return;
  if (!isAiScenarioRow(row)) {
    let reason = "";
    try {
      const { value } = await ElMessageBox.prompt("确认审核通过该场景？", "审核", { inputPlaceholder: "审核说明（可选）" });
      reason = value || "";
    } catch {
      return;
    }
    try {
      approveBusy.value = true;
      const approved = await approveE2eScenario(row.id, reason, undefined, row);
      if (!justCreated.value && !origin.value) ElMessage.success("已审核通过");
      approveBusy.value = false;
      await afterApproval(approved);
    } catch {
      /* 已由全局拦截器提示 */
    } finally {
      approveBusy.value = false;
    }
    return;
  }
  approveRow.value = row;
  approveReason.value = "";
  Object.keys(approveAcks).forEach((key) => (approveAcks[key] = false));
  approveVisible.value = true;
}

async function confirmApprove() {
  if (!approveRow.value) return;
  if (Object.values(approveAcks).some(Boolean) && !approveReason.value.trim()) {
    ElMessage.warning("勾选人工确认项时必须填写审核说明");
    return;
  }
  approveBusy.value = true;
  try {
    const approved = await approveE2eScenario(approveRow.value.id, approveReason.value, { ...approveAcks }, approveRow.value);
    ElMessage.success("已审核通过（人工确认，未做浏览器验证）");
    approveVisible.value = false;
    approveBusy.value = false;
    await afterApproval(approved);
  } catch {
    /* 已由全局拦截器提示 */
  } finally {
    approveBusy.value = false;
  }
}

async function rejectScenario(row: E2EScenario) {
  let reason = "";
  try {
    const { value } = await ElMessageBox.prompt("请填写驳回理由，提交后场景为草稿，理由保存在审核记录中", "驳回场景", {
      inputPlaceholder: "如：定位器不稳定，请改用文本定位",
      inputValidator: (text: string) => (text && text.trim() ? true : "驳回理由不能为空"),
    });
    reason = value.trim();
  } catch {
    return;
  }
  if (!reason) {
    ElMessage.warning("驳回理由不能为空");
    return;
  }
  try {
    await rejectE2eScenario(row.id, reason, row);
    ElMessage.success("已驳回，场景回到草稿状态");
    await load();
  } catch {
    /* 已由全局拦截器提示 */
  }
}

async function openHistory(row: E2EScenario) {
  historyVisible.value = true;
  historyName.value = row.name;
  historyCurrent.value = 0;
  historyItems.value = [];
  historyLoading.value = true;
  try {
    const data = await scenarioHistory(row.id);
    historyItems.value = data.items as ScenarioHistoryItem[];
    historyCurrent.value = data.current_version;
  } catch {
    /* 已由全局拦截器提示 */
  } finally {
    historyLoading.value = false;
  }
}

function changeSourceLabel(source: string) {
  const map: Record<string, string> = {
    manual: "手工编辑",
    ai: "智能发现",
    clone: "复制",
    rule: "规则模板",
  };
  return map[source] || source;
}

function formatTime(value: string | null) {
  if (!value) return "—";
  return value.replace("T", " ").slice(0, 19);
}

function snapshotField(item: ScenarioHistoryItem, key: string) {
  const value = item.snapshot[key];
  if (value === null || value === undefined || value === "") return "—";
  return String(value);
}

function stepsCount(item: ScenarioHistoryItem) {
  const steps = (item.snapshot.steps as unknown[] | undefined) ?? [];
  const cleanup = (item.snapshot.cleanup_steps as unknown[] | undefined) ?? [];
  return `${steps.length} 步 · 清理 ${cleanup.length} 步`;
}

function snapshotProject(item: ScenarioHistoryItem) {
  const pid = item.snapshot.project_id;
  if (pid === null || pid === undefined) return "未归属";
  const project = projects.value.find((p) => p.id === Number(pid));
  return project ? project.name : `项目 #${pid}`;
}

async function cloneScenario(row: E2EScenario) {
  try {
    await cloneE2eScenario(row.id);
    ElMessage.success("已复制");
    await load();
  } catch {
    /* 已由全局拦截器提示 */
  }
}

async function remove(row: E2EScenario) {
  try {
    await ElMessageBox.confirm(`确认删除场景「${row.name}」？`, "删除场景", { type: "warning" });
  } catch {
    return;
  }
  try {
    await deleteE2eScenario(row.id);
    ElMessage.success("已删除");
    await load();
  } catch {
    /* 已由全局拦截器提示 */
  }
}

function initializePage() {
  if (reqFilter.value) showRequirement(reqFilter.value);
  // 方案 63 §5：非法/非规范 review_status 归一——白名单外（含 all/未知值）回退「全部」并从地址栏移除，
  // 避免地址栏与实际筛选不一致；合法深链（draft/approved）保持不动。
  if (route.query.review_status !== undefined && rawQueryString(route.query.review_status) !== reviewFilter.value) {
    applyQueryPatch({ review_status: null });
  }
  if (route.query.scenario_id === undefined && route.query.create === "1") {
    // ?create=1：来自需求详情「去创建 Web 场景」——新建并预填所测需求
    openCreate();
    form.requirement_id = reqFilter.value;
    showOptions.value = !!form.requirement_id;
    captureBaseline();
  }
}

/** 方案 63 §5：review_status 路由同步（浏览器前进/后退、外部跳转）；非法/非规范值回退「全部」并清理 URL */
watch(
  () => route.query.review_status,
  (value) => {
    const next = reviewStatusFromQuery(value);
    // 非白名单值（all、空串、未知值）归一：从地址栏移除，避免与实际筛选不一致
    if (value !== undefined && rawQueryString(value) !== next) {
      applyQueryPatch({ review_status: null });
    }
    if (next !== reviewFilter.value) {
      reviewFilter.value = next;
      page.value = 1;
      load();
    }
  },
);

function showRequirement(id: number) {
  reqFilterTitle.value = "";
  void getRequirement(id, { silent: true }).then(detail => {
    if (reqFilter.value === id) reqFilterTitle.value = detail.requirement?.title || "";
  }).catch(() => {});
}
watch(() => route.query.requirement_id, value => {
  const next = sourceId(value);
  if (next === reqFilter.value) return;
  reqFilter.value = next;
  reqFilterTitle.value = "";
  if (next) showRequirement(next);
  void search();
});

function clearReqFilter() {
  reqFilter.value = null;
  reqFilterTitle.value = "";
  page.value = 1;
  // R-07：清除筛选必须同步 URL，刷新/复制链接状态一致
  const query = { ...(route.query as Record<string, string>) };
  delete query.requirement_id;
  router.replace({ query });
  load();
}
</script>

<style scoped>
.toolbar :deep(.el-button + .el-button) { margin-left: 0; }
.scene-tools, .scene-line, .scene-actions { display: flex; gap: 5px 12px; flex-wrap: wrap; align-items: center; }
.scene-tools { margin-bottom: 10px; font-size: 13px; line-height: 1.6; }
.scene-tools :deep(.el-button+.el-button), .scene-actions :deep(.el-button+.el-button) { margin: 0; }
.scene-table :deep(.cell) { white-space: normal; line-height: 1.6; word-break: normal; overflow-wrap: anywhere; }
.scene-table .muted { font-size: 12px; }
.scene-grid {
  display: grid; grid-template-columns: minmax(0, 1.25fr) minmax(138px, .8fr) minmax(0, 1fr) minmax(230px, 1.1fr);
  gap: 12px; align-items: center; font-size: 13px; padding: 4px 0;
}
.scene-grid strong { color: var(--app-text-primary); font-size: 14px; }
.scene-grid a { text-decoration: none; color: var(--el-color-primary); }
.scene-grid a:hover { text-decoration: underline; }
.scene-grid .caution { color: var(--app-warning-text); font-size: 12px; }
.scene-line { gap: 5px; }
.scene-actions { gap: 4px 10px; }
.scene-actions :deep(.el-button) { min-height: 29px; font-size: 13px; }
.compact .scene-grid { grid-template-columns: 1fr; gap: 7px; font-size: 14px; padding: 9px 0; }
.compact .scene-actions :deep(.el-button) { min-height: 36px; font-size: 14px; }
.compact .scene-grid > div { min-width: 0; }
.compact :deep(.el-table__body .el-table-column--selection) { vertical-align: top; padding-top: 13px; }
.trial-name { min-width: 0; overflow-wrap: anywhere; }
.queue-nav, .review-hints {
  display: flex; align-items: center; gap: 6px 12px; flex-wrap: wrap;
  font-size: 13px; line-height: 1.6; overflow-wrap: anywhere;
}
.queue-nav { padding: 8px 20px; background: var(--el-color-primary-light-9); }
.correction { flex: none; }
.correction > div { margin-right: auto; }
.correction .el-button { margin: 0; min-height: 32px; }
.origin-note { font-size: 13px; color: var(--el-text-color-secondary); line-height: 1.6; }
.queue-nav strong { margin-right: auto; }
.review-hints { padding: 0 0 12px; }
.review-text { width:100%; background: var(--el-color-primary-light-9); border-radius: 8px; padding: 8px 12px; font-size: 14px; }
.step-help summary { cursor:pointer; color: var(--el-color-primary); line-height: 2.2; font-size: 13px; }
.step-actions { display:flex; gap:8px; }
.step-actions .el-button { margin-left:0; }
.editor-footer .el-button + .el-button, .queue-nav .el-button + .el-button { margin-left: 0; }
.editor {
  display: flex;
  flex-direction: column;
  height: 100%;
}
.editor-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 14px 20px;
  border-bottom: 1px solid var(--app-border);
  background: var(--app-card-bg);
  flex-shrink: 0;
}
.head-left {
  display: flex;
  align-items: center;
  gap: 10px;
}
.head-title {
  font-size: 17px;
  font-weight: 600;
  color: var(--app-text-primary);
}
.head-sub {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 12px;
  color: var(--app-text-secondary);
  margin-top: 2px;
}
.dirty {
  color: var(--app-warning-text);
}
.saved {
  color: var(--app-success-text);
}
.incomplete-hint {
  font-size: 12px;
  color: var(--app-danger);
}
.editor-body {
  flex: 1;
  overflow-y: auto;
  padding: 16px 20px;
  background: var(--app-fill);
}
.card {
  background: var(--app-card-bg);
  border: 1px solid var(--app-border);
  border-radius: 10px;
  padding: 16px 18px;
  margin-bottom: 14px;
}
summary.card-title { cursor: pointer; line-height: 1.6; overflow-wrap: anywhere; }
.card-title {
  font-size: 14px;
  font-weight: 600;
  color: var(--app-text-primary);
  margin: 0 0 4px;
}
.info-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(240px, 1fr));
  gap: 12px 16px;
  margin-top: 10px;
}
.field {
  display: flex;
  flex-direction: column;
  gap: 4px;
}
.field-full {
  grid-column: 1 / -1;
}
.field-label {
  font-size: 12px;
  color: var(--app-text-secondary);
}
.required {
  color: var(--app-danger);
}
.section-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
}
.section-desc {
  margin: 6px 0 12px;
  font-size: 12px;
  color: var(--app-text-secondary);
  line-height: 1.7;
}
.section-head.clickable {
  cursor: pointer;
}
.chevron {
  color: var(--app-text-hint);
  transition: transform 0.15s;
  margin-top: 4px;
}
.chevron.rotated {
  transform: rotate(180deg);
}
.starter h3 { margin: 0; font-size: 15px; }
.starter p, .starter .muted { line-height: 1.6; font-size: 13px; }
.starter-actions { display:flex; flex-wrap:wrap; gap:8px; }
.starter-actions .el-button { margin-left:0; }
.field-success { padding: 6px 14px; color: var(--el-color-success-dark-2); background: var(--el-color-success-light-9);
  font-size: 14px; line-height: 1.5; }
.step-issue { display:flex; gap:8px; align-items:center; justify-content:space-between; }
.step-issue > .el-button { flex-shrink:0; min-height:32px; }
.field-error a { color: var(--el-color-primary-dark-2); text-decoration: underline; }
.field-error { padding: 6px 14px; font-size: 14px; line-height: 1.5; color: var(--app-danger);
  background: var(--el-color-danger-light-9); overflow-wrap:anywhere; max-height: 16dvh; overflow:auto; flex: none; }
.editor-footer {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 12px 20px;
  border-top: 1px solid var(--app-border);
  background: var(--app-card-bg);
  flex-shrink: 0;
}
.footer-tip {
  font-size: 12px;
  color: var(--app-text-secondary);
}
.spacer {
  flex: 1;
}
@media (max-width: 820px) {
  .editor-header, .editor-footer, .editor-body, .queue-nav { padding: 8px 10px; }
  .editor-header, .editor-footer, .section-head, .section-head > div { flex-wrap: wrap; gap: 6px; }
  .card { padding: 10px; }
  .info-grid { grid-template-columns: minmax(0, 1fr); }
  .footer-tip, .spacer { display: none; }
  .editor-body { min-width: 0; overflow-wrap: anywhere; }
  .editor-footer { justify-content: flex-end; }
  .editor-footer :deep(.el-button) { padding: 8px; min-height: 36px; margin-left: 0; }
}
</style>
