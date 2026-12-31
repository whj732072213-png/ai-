<template>
  <div class="page dashboard sd-page">
    <!-- 0. 持久错误条：失败源不伪装成 0/空库；重试只重拉失败源 -->
    <el-alert v-if="errorItems.length > 0" class="error-banner" type="error" :closable="false" show-icon>
      <template #title>{{ errorBannerTitle }}</template>
      <div class="error-banner-body">
        <ul class="error-list">
          <li v-for="item in errorItems" :key="item.key">
            <span class="error-source">{{ item.label }}</span>：{{ item.message }}
          </li>
        </ul>
        <el-button size="small" :loading="retryingErrors" title="重新加载失败的数据" @click="retryErrors">
          重试失败项
        </el-button>
      </div>
    </el-alert>

    <!-- AI 未配置：仅在明确读取到未配置时提示；配置读取失败显示「未知」，不误报 -->
    <el-alert
      v-if="!showQuickStart && aiConfigState === 'ok' && aiConfigured === false"
      class="ai-alert"
      title="尚未配置 AI 模型。可直接粘贴需求，或从「AI 需求分析」在本机起草测试准备单。"
      type="info"
      show-icon
      :closable="false"
    >
      <template #default>
        <el-button size="small" @click="go('/ai-config')">去「AI 配置」填写 API Key</el-button>
      </template>
    </el-alert>

    <!-- 顶栏：问候 + 状态带（运行中任务详情进抽屉，空闲不占首屏） -->
    <header class="topbar" aria-label="工作台状态">
      <div class="topbar-left">
        <span class="greet greet-main">{{ greeting }}，{{showQuickStart ? '欢迎使用' : '欢迎回来'}}</span>
        <span class="date" :title="todayFullText">{{ todayText }}</span>
      </div>
      <div class="topbar-right">
        <el-button v-if="offerQuickStart && fullDashboard" type="primary" link @click="setFullDashboard(false)">返回快速开始</el-button>
        <span class="chip" :title="localServiceHint">
          <span class="dot" :class="localServiceDot" aria-hidden="true"></span>{{ localServiceText }}
        </span>
        <span class="chip chip-ai" :class="[`ai-${aiStatus.kind}`]" :title="aiStatus.hint" role="status" aria-live="polite">
          <el-icon v-if="aiStatus.dot === 'fail'" class="abnormal" aria-hidden="true"><Warning /></el-icon>
          <span v-else class="dot" :class="aiStatus.dot" aria-hidden="true"></span>
          <span>{{ aiStatus.text }}</span>
          <span v-if="aiLatencyInfo.show" class="chip-latency" :title="aiLatencyInfo.hint">{{ aiLatencyInfo.label }} {{ aiLatencyInfo.text }}</span>
          <button
            v-if="aiConfigState === 'ok' && aiConfigured === true"
            type="button"
            class="link-btn-inline"
            :disabled="aiTesting"
            aria-label="检测 AI 连接"
            :title="aiActionTitle"
            @click="checkAiConnection"
          >{{ aiTesting ? "检测中" : "检测连接" }}</button>
        </span>
        <span class="chip" :title="jobsChipHint" role="status" aria-live="polite">
          <span class="dot" :class="jobsChipDot" aria-hidden="true"></span>
          <span>{{ jobsChipText }}</span>
          <button type="button" class="link-btn-inline" aria-label="查看运行中任务详情" @click="openJobsDrawer">详情</button>
        </span>
        <span class="chip updated" :title="dataUpdatedHint">
          <span class="dot" aria-hidden="true"></span>数据更新于 {{ dataUpdatedText }}
        </span>
      </div>
    </header>

    <DashboardStart v-if="showQuickStart" :links="LAUNCH_ITEMS" :needs-key="aiConfigured===false"
      @open="go" @overview="setFullDashboard(true)" />
    <div v-else class="grid">
      <!-- 当前最高优先级的操作仅出现在 NOW，其余入口沿用原路由。 -->
      <section class="card focus span7" aria-label="NOW 当前最该处理">
        <div class="focus-body">
          <div class="focus-main">
            <!-- 加载态 -->
            <div v-if="nowKind === 'loading'" class="now now-loading" role="status">
              <div class="focus-top"><span class="eyebrow">NOW · 现在最该处理</span></div>
              <h2 class="sd-skeleton-title">正在汇总当前重点…</h2>
              <div class="focus-sub">读取待办、执行与复核状态</div>
            </div>

            <!-- 汇总失败态：不误报「全部完成」，也不拿历史失败当前待办 -->
            <div v-else-if="nowKind === 'error'" class="now now-error" role="alert">
              <div class="focus-top">
                <span class="eyebrow">NOW · 现在最该处理</span>
                <span class="focus-badge red"><el-icon><Warning /></el-icon>暂无法汇总</span>
              </div>
              <div class="focus-actions">
                <div class="focus-headline">
                  <h2>暂时无法确认当前最该处理的事项</h2>
                  <button type="button" class="btn btn-primary" :disabled="retryingErrors" @click="retryErrors">{{ retryingErrors ? "重试中…" : "重试失败项" }}</button>
                </div>
                <div class="focus-sub">{{ summaryState === 'error' ? summaryError || '汇总数据加载失败' : '部分数据源加载失败，请重试失败项' }}</div>
                <div class="focus-links">
                  <button type="button" class="btn btn-ghost" @click="go(allExecRoute)">查看{{ allExecLabelSpaced }}</button>
                </div>
              </div>
            </div>

            <!-- 当前未解决异常：唯一进入 NOW 的失败类事项 -->
            <div v-else-if="nowKind === 'anomaly' && nowAnomaly" class="now now-anomaly">
              <div class="focus-top">
                <span class="eyebrow">NOW · 现在最该处理</span>
                <span class="focus-badge red" :title="nowBadgeTitle"><el-icon><Warning /></el-icon>{{ nowAnomaly.degraded ? "执行失败 · 待确认" : `当前有 ${unresolvedAnomalies.length} 项失败待处理` }}</span>
              </div>
              <div class="focus-actions">
                <div class="focus-headline">
                  <h2 v-if="!nowAnomaly.degraded" :title="nowAnomalyHeadline">{{ nowAnomalyHeadline }}</h2>
                  <h2 v-else>近 {{ windowDays }} 天有 <span class="big">{{ nowAnomaly.failed }}</span> 次执行失败待确认</h2>
                  <button
                    v-if="!nowAnomaly.degraded"
                    type="button"
                    class="btn btn-primary"
                    aria-label="查看待处理失败记录"
                    :title="`打开待处理失败：${nowAnomaly.kind === 'web' ? 'Web 自动化执行记录' : '接口执行记录'} #${nowAnomaly.id}${nowAnomaly.context ? `「${nowAnomaly.context}」` : ' '}的${nowAnomaly.kind === 'web' ? '失败报告' : '失败详情'}`"
                    @click="go(nowAnomaly.route)"
                  >
                    {{ nowAnomalyActionLabel }} <el-icon><ArrowRight /></el-icon>
                  </button>
                  <button v-else type="button" class="btn btn-primary" @click="go(allExecRoute)">查看{{ allExecLabelSpaced }} <el-icon><ArrowRight /></el-icon></button>
                </div>
                <div class="focus-sub">
                  <template v-if="!nowAnomaly.degraded"><span :title="nowAnomalySubline">{{ nowAnomalySubline }}</span></template>
                  <template v-else><span>执行明细加载失败，无法判断是否待处理</span></template>
                </div>
                <div class="focus-impact">{{ nowHistoryText }}</div>
                <div class="focus-links">
                  <button type="button" class="btn btn-ghost" @click="go(allExecRoute)">{{ allExecLabel }}</button>
                  <span class="focus-sub">{{ nowExtra }}</span>
                </div>
              </div>
            </div>

            <!-- 无未解决异常：回退到最高优先级真实待办 -->
            <div v-else-if="nowKind === 'work' && nowWork" class="now now-work">
              <div class="focus-top">
                <span class="eyebrow">NOW · 现在最该处理</span>
                <span class="focus-badge amber"><el-icon><component :is="nowWork.icon" /></el-icon>最高优先级</span>
              </div>
              <div class="focus-actions">
                <div class="focus-headline">
                  <h2>
                    {{ nowWork.title }}
                    <template v-if="nowWork.count > 0"> <span class="big">{{ nowWork.count }}</span> <span class="unit">{{ nowWork.countUnit }}待处理</span></template>
                  </h2>
                  <button type="button" class="btn btn-primary" :aria-label="nowWork.actionAria" :title="nowWork.titleAttr" @click="go(nowWork.actionRoute)">
                    {{ nowWork.actionLabel }} <el-icon><ArrowRight /></el-icon>
                  </button>
                </div>
                <div class="focus-sub">
                  <span>{{ nowWork.impact }}</span>
                  <template v-if="latestFailedTarget"><span class="sep">/</span>当前没有待处理的失败</template>
                  <div class="focus-impact"><el-icon aria-hidden="true"><CircleCheck /></el-icon>{{ nowHistoryText }}</div>
                </div>
                <div class="focus-links">
                  <button type="button" class="btn btn-ghost" aria-label="滚动到待办队列" title="滚动到待办队列并展开全部待办" @click="scrollToQueue">查看全部待办 <el-icon aria-hidden="true"><ArrowRight /></el-icon></button>
                  <span v-if="nowExtra" class="focus-sub">{{ nowExtra }}</span>
                </div>
              </div>
            </div>

            <!-- 全部完成：正常完成态，不制造新待办 -->
            <div v-else class="now now-clear">
              <div class="focus-top">
                <span class="eyebrow">NOW · 当前状态</span>
                <span class="focus-badge green"><el-icon><CircleCheck /></el-icon>全部完成</span>
              </div>
              <div class="focus-actions">
                <div class="focus-headline">
                  <h2>当前没有需要处理的异常或待办</h2>
                  <button type="button" class="btn btn-primary" @click="go(allExecRoute)">查看{{ allExecLabelSpaced }} <el-icon><ArrowRight /></el-icon></button>
                </div>
                <div class="focus-sub">
                  <template v-if="latestOkTarget"><span>最近一次成功 #{{ latestOkTarget.id }}</span><span class="sep">/</span></template>
                  <span v-if="execRunLevel.failed > 0">没有待处理的失败</span><span v-if="execRunLevel.failed > 0" class="sep">/</span>
                  <span>待办已清空</span>
                </div>
                <div class="focus-impact ok">{{ nowHistoryText }}</div>
                <div class="focus-links">
                  <button type="button" class="btn btn-ghost" @click="go('/projects')">全部项目</button>
                </div>
              </div>
            </div>
          </div>

          <!-- 真实最近 8 次 Web 终态执行信号条（历史失败弱化；当前未解决红色；取消/中断灰色） -->
          <div v-if="signalBars.length" class="focus-signal" aria-label="最近 8 次 Web 执行信号">
            <span class="eyebrow">最近 8 次 · 旧→新</span>
            <div class="sig-bars">
              <button
                v-for="bar in signalBars"
                :key="bar.id"
                type="button"
                class="sig-bar"
                :class="bar.cls"
                :title="bar.title"
                :aria-label="bar.aria"
                @click="go(bar.route)"
              ></button>
            </div>
            <div>Web · <span class="sig-legend" :title="signalLegendTitle">{{ signalLegend }}</span></div>
            <div class="sig-note" :title="signalNoteTitle">{{ signalNote }}</div>
          </div>
        </div>

        <div class="focus-foot" role="group" aria-label="快捷启动">
          <button type="button" class="prepare-now" title="在本机起草测试准备单，无需上传文档"
            @click="go(draftPath)">
            <el-icon aria-hidden="true"><EditPen /></el-icon>粘贴需求
          </button>
          <button
            v-for="item in LAUNCH_ITEMS"
            :key="item.key"
            type="button"
            class="quick"
            :aria-label="item.title"
            :title="item.title"
            @click="go(item.route)"
          >
            <span class="q-ic" aria-hidden="true"><el-icon><component :is="item.icon" /></el-icon></span>{{ item.label }}
          </button>
        </div>
      </section>

      <!-- 运行脉搏：统计口径完全保留（运行级/项级/分域/排除状态） -->
      <section class="card pulse span5" aria-label="运行脉搏">
        <div class="card-head">
          <span class="card-title"><el-icon class="ic" aria-hidden="true"><Activity /></el-icon>运行脉搏 <span class="card-hint">近 {{ windowDays }} 天执行概况<span v-if="execWindowRange"> · {{ execWindowRange }}</span></span></span>
          <el-popover v-if="execState === 'ok' && execReady" placement="bottom-end" :width="430" trigger="click">
            <template #reference>
              <button type="button" class="icon-btn pulse-info-btn" aria-label="查看运行统计口径" title="执行统计口径"><el-icon><InfoFilled /></el-icon></button>
            </template>
            <div class="stat-info">
              <p><b>统计周期</b>：近 {{ windowDays }} 天（{{ execWindowRange || "按开始时间" }}；UTC 存储、本地展示；按 started_at 过滤）。</p>
              <p><b>运行级</b>：{{ execRunLevel.runs }} 次执行、{{ execRunLevel.terminal }} 次终态，{{ execRunLevel.passed }} 次通过、{{ execRunLevel.failed }} 次失败；通过率 {{ formatRatio(execRunLevel.rate) }}（{{ execRunLevel.passed }}/{{ execRunLevel.terminal }} 次终态）。取消 {{ execRunLevel.cancelled }}、中断 {{ execRunLevel.interrupted }} 计入分母；执行中 {{ execRunningRuns }} 不计入。</p>
              <p><b>项级</b>：通过项 {{ execItemLevel.passed }}、失败项 {{ execItemLevel.failed }}、跳过项 {{ execSkippedItems }}；项级通过率 {{ formatRatio(execItemLevel.rate) }}（分母 {{ execItemDenominator }} 项 = 通过项+失败项；跳过项不计入）。</p>
              <p><b>分域</b>：接口 {{ execApi.runs }} 次（通过 {{ execApi.completed_runs }}、失败 {{ execApi.failed_runs }}）；Web UI {{ execWeb.runs }} 次（通过 {{ execWeb.passed_runs }}、失败 {{ execWeb.failed_runs }}，其中异常 {{ execWeb.error_runs }}）。Web 失败 = failed + error；接口运行级失败 = status failed。</p>
              <p><b>失败定位</b>：失败数按运行级口径；点击失败数打开「最近失败记录」（Web → `/e2e/runs?id=`，接口 → `/executions?id=`；按开始时间取最新一条，与「最近失败」胶囊及最近执行一致）；待处理失败见 NOW/待办与最近执行置顶。完整历史见执行记录（可按 Web/接口域筛选）。</p>
              <p class="info-note">口径边界：接口执行 completed 但存在失败用例时，计入项级失败并显示「用例有失败」，不计入运行级失败（既有统计口径，不重算）；E2E 跳过=blocked+skipped，接口跳过=失效+冲突；缺开始时间 {{ execExcludedNoStart }} 条未计入窗口（全量统计）；分母为 0 时通过率显示「—」。数据来自汇总接口，与 `/api/e2e/runs/stats` 同源。</p>
              <p class="info-note">Signal Desk 语义（白话版）：NOW/待办里的「执行失败」只算<b>待处理失败</b>——同一套件（无套件看单场景；接口看同一项目）最近一次执行失败/异常，并且之后还没有通过；看全部历史，不限 30 天、也不受列表 50 条限制。之后同组跑通了标「<b>后来已通过</b>」；失败后又被更晚失败/取消/中断取代、后来没跑通标「<b>后来没通过</b>」；两种旧失败都不占待办，只留在运行脉搏、信号条和最近执行里。「后来已通过」只说明后来跑通了，不代表问题已修好。</p>
            </div>
          </el-popover>
        </div>

        <div v-if="execState === 'loading'" class="sd-loading" role="status">正在读取执行统计…</div>
        <div v-else-if="execState === 'error'" class="panel-error" role="alert">
          <div class="panel-error-title">执行统计加载失败</div>
          <div class="panel-error-msg">{{ sourceErrorText("executions") }}</div>
          <el-button size="small" aria-label="重试加载执行统计" @click="retryErrors">重试</el-button>
        </div>
        <template v-else-if="execReady && execRunLevel.runs > 0">
          <div class="pulse-top">
            <div
              class="ring-wrap"
              :class="{
                'has-failures': execRunLevel.failed > 0 || execItemLevel.failed > 0,
                'in-progress': execRunningRuns > 0,
                'no-rate': execRunLevel.rate == null,
                'partial-rate': execRunLevel.rate != null && execRunLevel.rate < 1,
              }"
              role="img"
              :aria-label="execRingAria"
            >
              <svg viewBox="6 6 108 108" aria-hidden="true">
                <circle class="ring-bg" cx="60" cy="60" r="50"></circle>
                <circle
                  class="ring-fg"
                  cx="60"
                  cy="60"
                  r="50"
                  :style="{ strokeDasharray: `${EXEC_RING_CIRCUMFERENCE} ${EXEC_RING_CIRCUMFERENCE}`, strokeDashoffset: execRingOffset }"
                ></circle>
              </svg>
              <div class="ring-center">
                <b class="stat-num">{{ formatRatio(execRunLevel.rate) }}</b>
                <span>运行通过率</span>
              </div>
            </div>
            <div class="pulse-stats">
              <div class="pstat"><span class="k">执行</span><span class="v stat-num">{{ execRunLevel.runs }}<small>次</small></span></div>
              <div class="pstat pass"><span class="k">通过</span><span class="v stat-num">{{ execRunLevel.passed }}<small>次</small></span></div>
              <button
                type="button"
                class="pstat fail"
                :class="{ abnormal: execRunLevel.failed > 0 }"
                :aria-label="failedCellAria"
                :title="failedCellTitle"
                @click="go(failedRoute)"
              ><span class="k">失败</span><span class="v stat-num">{{ execRunLevel.failed }}<small>次</small></span></button>
            </div>
          </div>
          <div class="pulse-sub">{{ execRunSubline }}</div>
          <div class="pulse-split">
            <span>项级 <b>{{ execItemLevel.passed }}</b> 通过 · <span :class="{ abnormal: execItemLevel.failed > 0 }"><b>{{ execItemLevel.failed }}</b> 失败</span> · <b>{{ execSkippedItems }}</b> 跳过 · <b>{{ formatRatio(execItemLevel.rate) }}</b></span>
            <span>Web UI <b>{{ execWeb.runs }}</b> 次 · 接口 <b>{{ execApi.runs }}</b> 次</span>
          </div>
          <div class="pulse-recent">
            <button
              v-if="latestFailedPill"
              type="button"
              class="rpill red"
              :class="{ hist: !latestFailedPill.current, uncovered: !latestFailedPill.current && !latestFailedPill.covered && !latestFailedPill.unknown }"
              :aria-label="`最近失败 ${latestFailedPill.kind === 'web' ? 'Web 执行' : '接口执行'} #${latestFailedPill.id}`"
              :title="latestFailedPill.current ? `打开待处理失败：${latestFailedPill.kind === 'web' ? 'Web 执行' : '接口执行'} #${latestFailedPill.id}` : latestFailedPill.unknown ? `打开最近失败记录：${latestFailedPill.kind === 'web' ? 'Web 执行' : '接口执行'} #${latestFailedPill.id}（执行明细加载失败，是否待处理待确认）` : latestFailedPill.covered ? `打开最近失败记录：${latestFailedPill.kind === 'web' ? 'Web 执行' : '接口执行'} #${latestFailedPill.id}（后来已通过，不占待办）` : `打开最近失败记录：${latestFailedPill.kind === 'web' ? 'Web 执行' : '接口执行'} #${latestFailedPill.id}（后来没通过，仅作历史记录，不占待办）`"
              @click="go(latestFailedPill.route)"
            >最近失败 {{ latestFailedPill.kind === "web" ? "Web" : "接口" }} #{{ latestFailedPill.id }} <small>{{ latestFailedPill.current ? "待处理" : latestFailedPill.unknown ? "待确认" : latestFailedPill.covered ? "后来已通过" : "后来没通过" }}</small></button>
            <button
              v-if="latestOkTarget"
              type="button"
              class="rpill green"
              :aria-label="`最近成功 ${latestOkTarget.kind === 'web' ? 'Web 执行' : '接口执行'} #${latestOkTarget.id}`"
              :title="`打开最近成功记录：${latestOkTarget.kind === 'web' ? 'Web 执行' : '接口执行'} #${latestOkTarget.id}`"
              @click="go(latestOkTarget.route)"
            >最近成功 {{ latestOkTarget.kind === "web" ? "Web" : "接口" }} #{{ latestOkTarget.id }}</button>
            <span class="pulse-link-note">点击直达记录</span>
          </div>
        </template>
        <div v-else class="sd-empty">近 {{ windowDays }} 天暂无执行记录。可到「接口回归」运行用例，或在「Web 自动化」试跑场景。</div>
      </section>

      <!-- ===== Row 2 · 待处理队列（治理 5 类合并展开）+ 最近处理 / 最近工作 ===== -->
      <section class="card queue span7" id="queue" aria-label="待处理队列">
        <div class="card-head">
          <span class="card-title">
            <el-icon class="ic" aria-hidden="true"><ListTodo /></el-icon>待处理队列
            <span v-if="workState === 'ok'" class="card-hint" title="按失败风险与业务影响排序：执行失败 → 待复核/审核 → 质疑点 → 恢复/回溯">{{ workTotal }} 项 · 按风险排序</span>
          </span>
          <div v-if="workState === 'ok' && queueRows.length > 0" class="qtabs" role="tablist" aria-label="待办分类筛选">
            <button
              v-for="tab in queueTabs"
              :key="tab.key"
              type="button"
              class="qtab"
              :class="{ on: queueFilter === tab.key }"
              role="tab"
              :aria-selected="queueFilter === tab.key"
              @click="setQueueFilter(tab.key)"
            >{{ tab.label }} <b>{{ tab.count }}</b></button>
          </div>
        </div>

        <div v-if="workState === 'loading'" class="queue-loading" role="status">
          <div class="sd-skeleton-row"></div><div class="sd-skeleton-row"></div><div class="sd-skeleton-row"></div>
        </div>
        <div v-else-if="workState === 'error'" class="panel-error" role="alert">
          <div class="panel-error-title">{{ workErrorTitle }}</div>
          <div class="panel-error-msg">{{ workErrorSummary }}</div>
          <ul v-if="workErrors.length" class="work-error-list">
            <li v-for="err in workErrors" :key="err.key"><b>{{ err.title }}</b>：{{ err.message }}</li>
          </ul>
          <el-button size="small" :loading="retryingErrors" aria-label="重试加载待办" @click="retryErrors">重试失败项</el-button>
        </div>
        <div v-else-if="workState === 'empty'" class="q-empty">
          <span class="empty-ic"><el-icon><CircleCheck /></el-icon></span>
          <b>待办已清空</b>
          <span>当前没有待处理的失败或待办事项；草稿与已失效资产不计入待办。</span>
          <button type="button" class="link-btn-inline" @click="go(allExecRoute)">查看{{ allExecLabelSpaced }} →</button>
        </div>
        <template v-else>
          <div v-if="workPartialWarning" class="work-warning" role="status">
            <el-icon aria-hidden="true"><Warning /></el-icon>
            <span>部分数据加载失败，以下待办可能不完整；请重试页面顶部列出的失败项。</span>
          </div>
          <div v-if="queueRowsFiltered.length === 0" class="sd-empty">当前筛选下没有待办事项。</div>
          <template v-else>
            <div class="q-list">
              <template v-for="(row, idx) in queueRowsFiltered" :key="row.key">
                <div
                  class="q-row"
                  :class="[{ 'wide-only': row.wideOnly && queueFilter === 'all' && !showAllQueue }, { 'governance-row': row.isGov }]"
                  :data-kind="row.kind"
                >
                  <span class="q-idx">{{ padIndex(idx + 1) }}</span>
                  <span class="q-icon" :class="row.tone" aria-hidden="true"><el-icon><component :is="row.icon" /></el-icon></span>
                  <div class="q-main">
                    <span class="q-name">{{ row.title }}</span>
                    <span class="q-count" :class="{ red: row.countTone === 'danger' }">{{ row.countText }}</span>
                    <span class="q-meta" :title="row.titleAttr">{{ row.meta }}</span>
                  </div>
                  <template v-if="row.isGov">
                    <button
                      type="button"
                      class="g-more"
                      :aria-expanded="showGovDetail"
                      :aria-label="showGovDetail ? '收起质疑点明细' : '展开质疑点明细'"
                      :aria-controls="showGovDetail ? 'gov-detail' : undefined"
                      @click="toggleGovDetail"
                    >{{ showGovDetail ? "收起" : "展开" }} {{ governanceRows.length }} 类 <el-icon><ArrowRight /></el-icon></button>
                  </template>
                  <template v-else>
                    <button
                      type="button"
                      class="btn btn-ghost"
                      :aria-label="row.actionAria"
                      :title="row.titleAttr"
                      @click="go(row.actionRoute)"
                    >{{ row.actionLabel }} <el-icon aria-hidden="true"><ArrowRight /></el-icon></button>
                  </template>
                </div>
                <div v-if="row.isGov && showGovDetail" id="gov-detail" class="gov-detail">
                  <div v-for="g in governanceRows" :key="g.key" class="gov-sub">
                    <span class="gs-name">{{ g.label }}</span>
                    <span class="gs-metrics" :title="g.titleAttr">开放质疑点 <b>{{ g.open }}</b><span class="sep">·</span>涉及 <b>{{ g.reqText }}</b> 条需求<span class="sep">·</span><span class="act">当前可处理 <b>{{ g.actionable }}</b>（{{ g.actionReqText }} 条需求）</span></span>
                    <button
                      type="button"
                      class="btn btn-ghost"
                      :aria-label="g.actionAria"
                      :title="g.titleAttr"
                      @click="go(g.actionRoute)"
                    >{{ g.actionLabel }}</button>
                  </div>
                  <div class="gov-note">开放质疑点 = 需求上待澄清问题的条数（不是待办任务数）；涉及需求 = 需求页按类型筛选后的需求数；当前可处理 = 位于待复核（非失效）需求上的开放质疑点条数；「去处理 / 查看」按钮按对应需求数跳转（按钮数字=目标页需求条数）；信息不足/待确认单列。三口径与统计口径不变。</div>
                </div>
              </template>
            </div>
            <div class="q-foot">
              <span v-if="queueFilter !== 'all'" class="narrow-only">当前筛选：{{ activeQueueFilterSummary }}</span>
              <template v-else>
                <span class="narrow-only">{{ showAllQueue ? `已显示全部 ${queueRows.length} 行（${workTotal} 项；质疑点 ${governanceRows.length} 类合并为 1 行，可展开）` : `未展开：${queueHiddenText}` }}</span>
                <span class="wide-only">质疑点 {{ governanceRows.length }} 类合并 1 行可展开；已失效恢复与待回溯已列出；共 {{ workTotal }} 项 / {{ queueRows.length }} 行</span>
              </template>
              <button
                type="button"
                class="link-btn-inline"
                :class="{ 'queue-toggle-all': queueFilter === 'all' }"
                :aria-label="queueFilter !== 'all' || !showAllQueue ? '查看全部待办' : '收起其余待办'"
                @click="toggleQueueAll"
              >
                {{ queueFilter !== 'all' ? `查看全部 ${workTotal} 项` : showAllQueue ? "收起其余待办 ↑" : `查看全部 ${workTotal} 项（展开其余待办）↓` }}
              </button>
            </div>
          </template>
        </template>
      </section>

      <div class="stack span5">
        <!-- 最近处理：真实最近审核/编辑记录；仅当对象路由有效时显示继续处理；无有效记录隐藏 -->
        <section v-if="lastWorkPosition" class="card resume" aria-label="最近处理">
          <div class="resume-top">
            <span class="card-title"><el-icon class="ic" aria-hidden="true"><History /></el-icon>最近处理</span>
            <span class="card-hint">最近审核/编辑记录</span>
          </div>
          <div class="resume-obj">
            <span class="trunc" :title="lastWorkPosition.text">{{ lastWorkPosition.text }}</span>
            <button
              type="button"
              class="btn btn-secondary"
              :title="lastWorkPosition.tooltip"
              :aria-label="lastWorkPosition.aria"
              @click="go(lastWorkPosition.route)"
            >{{ lastWorkPosition.ctaLabel }} <el-icon><ArrowRight /></el-icon></button>
          </div>
          <div class="resume-sub"><span>{{ lastWorkPosition.timeText }}</span><span class="muted">·</span><span>最近审核/编辑记录，非浏览历史</span></div>
        </section>

        <!-- 最近工作：最近执行（异常优先：当前未解决 → 时间倒序） / 最近操作（时间倒序） -->
        <section class="card recent" aria-label="最近工作">
          <div class="card-head">
            <span class="card-title"><el-icon class="ic" aria-hidden="true"><Clock /></el-icon>最近工作</span>
            <span class="recent-head-actions">
              <button
                v-if="recentTab === 'exec'"
                type="button"
                class="icon-refresh"
                :disabled="execRefreshing"
                aria-label="刷新最近动态"
                :title="refreshExecTitle"
                @click="refreshRecentExecNow"
              ><el-icon :class="{ spinning: execRefreshing }"><Refresh /></el-icon></button>
              <button type="button" class="link-btn-inline" :aria-label="recentTab === 'exec' ? `查看全部${allExecLabelSpaced}` : '查看全部操作记录'" @click="recentFootAction">全部 →</button>
            </span>
          </div>
          <div class="tabs" role="tablist" aria-label="最近工作视图">
            <button
              id="exec-tab"
              type="button"
              class="tab"
              :class="{ on: recentTab === 'exec' }"
              role="tab"
              :aria-selected="recentTab === 'exec'"
              aria-controls="exec-panel"
              @click="setRecentTab('exec')"
            >最近执行</button>
            <button
              id="ops-tab"
              type="button"
              class="tab"
              :class="{ on: recentTab === 'ops' }"
              role="tab"
              :aria-selected="recentTab === 'ops'"
              aria-controls="ops-panel"
              @click="setRecentTab('ops')"
            >最近操作</button>
            <span
              v-if="recentTab === 'exec'"
              class="prio-pill"
              title="失败优先：待处理的失败置顶；其余按开始时间倒序；后来已通过的失败不置顶，标「后来已通过」；后来没通过的失败标「后来没通过」"
            >失败优先</span>
            <span v-else class="prio-pill neutral" title="最近操作按时间倒序">时间倒序</span>
          </div>

          <div v-show="recentTab === 'exec'" id="exec-panel" role="tabpanel" aria-labelledby="exec-tab">
            <div v-if="recentExecState === 'loading'" class="sd-loading" role="status">正在读取最近执行…</div>
            <div v-else-if="recentExecState === 'error'" class="panel-error" role="alert">
              <div class="panel-error-title">最近执行加载失败</div>
              <div class="panel-error-msg">{{ feedErrorSummary }}</div>
              <el-button size="small" aria-label="重试加载最近执行" @click="retryErrors">重试</el-button>
            </div>
            <div v-else-if="recentExecState === 'empty'" class="sd-empty">暂无执行记录。</div>
            <template v-else>
              <div v-if="apiFeedState === 'error'" class="feed-error-row" role="alert">
                <span>接口执行动态加载失败：{{ apiFeedError }}</span>
                <button type="button" class="link-btn-inline" @click="retryErrors">重试</button>
              </div>
              <div v-if="e2eFeedState === 'error'" class="feed-error-row" role="alert">
                <span>Web 执行动态加载失败：{{ e2eFeedError }}</span>
                <button type="button" class="link-btn-inline" @click="retryErrors">重试</button>
              </div>
              <div class="exec-list">
              <button
                v-for="row in recentExecRows"
                :key="row.key"
                type="button"
                class="exec-row"
                :class="{ 'wide-only': row.wideOnly }"
                :title="row.titleAttr"
                :aria-label="`${row.kind === 'web' ? 'Web 执行' : '接口执行'} #${row.id}，${row.statusText}${row.current ? '，待处理' : row.historical ? (row.covered ? '，后来已通过' : '，后来没通过') : ''}，打开记录`"
                @click="go(row.route)"
              >
                <span class="exec-kind">{{ row.kindLabel }}</span>
                <span class="exec-id">#{{ row.id }}</span>
                <span class="exec-state" :class="[row.statusClass, { historical: row.historical }]">
                  <el-icon v-if="row.statusClass === 'ok'" aria-hidden="true"><CircleCheck /></el-icon>
                  <el-icon v-else-if="row.statusClass === 'fail'" aria-hidden="true"><CircleClose /></el-icon>
                  <el-icon v-else-if="row.statusClass === 'running'" aria-hidden="true"><Clock /></el-icon>
                  <el-icon v-else-if="row.statusClass === 'warn'" aria-hidden="true"><Warning /></el-icon>
                  {{ row.statusText }}
                </span>
                <span v-if="row.historical && row.covered" class="hist-tag">后来已通过</span>
                <span v-if="row.historical && !row.covered" class="hist-tag uncovered">后来没通过</span>
                <span v-if="row.current" class="hist-tag current">待处理</span>
                <span class="exec-metrics">{{ row.metrics }}</span>
                <span class="exec-time">{{ row.timeText }}</span>
              </button>
              </div>
            </template>
          </div>

          <div v-show="recentTab === 'ops'" id="ops-panel" role="tabpanel" aria-labelledby="ops-tab">
            <div v-if="recentState === 'loading'" class="sd-loading" role="status">正在读取最近操作…</div>
            <div v-else-if="recentState === 'error'" class="panel-error" role="alert">
              <div class="panel-error-title">最近操作加载失败</div>
              <div class="panel-error-msg">{{ recentError }}</div>
              <el-button size="small" aria-label="重试加载最近操作" @click="retryErrors">重试</el-button>
            </div>
            <div v-else-if="visibleRecentRows.length === 0" class="sd-empty">暂无复核/编辑记录。</div>
            <div v-else class="ops-list">
              <button
                v-for="item in visibleRecentRows"
                :key="item.key"
                type="button"
                class="op-row"
                :aria-label="item.ariaLabel"
                :title="item.tooltip"
                @click="go(item.route)"
              >
                <span class="op-dot" :class="item.dot" aria-hidden="true"></span>
                <span class="op-name">{{ item.text }}<template v-if="item.count > 1"> · {{ item.count }} 次操作</template></span>
                <span class="op-time">{{ item.timeText }}</span>
              </button>
            </div>
            <div v-if="recentFoldedCount > 0 || hiddenRecentRowCount > 0" class="ops-note">
              <template v-if="recentFoldedCount > 0">另有 {{ recentFoldedCount }} 次同对象操作未展开；</template>
              <template v-if="hiddenRecentRowCount > 0">仅显示最近 {{ visibleRecentRows.length }} 条，另有 {{ hiddenRecentRowCount }} 条未显示；</template>
              完整记录见「全部记录」。
            </div>
          </div>

          <div class="recent-foot">
            <span>{{ recentFootText }}</span>
            <button
              type="button"
              class="link-btn-inline"
              :aria-label="recentTab === 'exec' ? `打开全部${allExecLabelSpaced}` : '打开全部操作记录'"
              @click="recentFootAction"
            >{{ recentFootActionLabel }}</button>
          </div>
        </section>
      </div>

      <!-- ===== Row 3 · 资产链路（五节点独立；无箭头）+ 项目动态（默认 5 行） ===== -->
      <section class="card pipeline-card span7" aria-label="资产链路">
        <div class="card-head">
          <span class="card-title"><el-icon class="ic" aria-hidden="true"><Layers /></el-icon>资产链路 <span class="card-hint">按资产类型独立统计 · 一眼看积压</span></span>
          <div class="pipe-sum">
            <template v-if="assetsState === 'ok' && assetOverview">
              <div class="pipe-summary">
                <span :title="`待复核资产 = 需求 ${assetOverview.reviewParts[0].count} + 测试点 ${assetOverview.reviewParts[1].count} + 用例 ${assetOverview.reviewParts[2].count}（均未失效）；合计不设整体跳转，可在下方节点按类型进入`">待复核资产 <b>{{ assetOverview.reviewTotal }}</b></span>
                <span :title="`已失效需求 ${assetOverview.staleRequirements} 条（含待复核/草稿等原状态）；需先恢复再复核；点击「已失效」chip 或展开全部状态进入`">已失效需求 <b>{{ assetOverview.staleRequirements }}</b></span>
                <span :title="`草稿用例 ${assetOverview.draftTestcases} 条（未失效，含历史 generated）；尚未进入复核；可点用例节点「草稿」或展开全部状态进入`">草稿用例 <b>{{ assetOverview.draftTestcases }}</b></span>
              </div>
              <button
                type="button"
                class="link-btn-inline"
                :aria-expanded="showAssetStates"
                :aria-label="showAssetStates ? '收起全部状态' : '展开全部状态'"
                :title="showAssetStates ? '收起总量与状态分布' : '展开全部状态矩阵（项目/文档/需求/测试点/用例 × 总量与 5 状态）'"
                @click="showAssetStates = !showAssetStates"
              >{{ showAssetStates ? "收起" : "全部状态" }}</button>
            </template>
            <span v-else-if="assetsState === 'loading'" class="card-hint">正在读取资产统计…</span>
          </div>
        </div>
        <div v-if="assetsState === 'error'" class="panel-error" role="alert">
          <div class="panel-error-title">测试资产统计加载失败</div>
          <div class="panel-error-msg">{{ sourceErrorText("assets") }}</div>
          <el-button size="small" aria-label="重试加载测试资产统计" @click="retryErrors">重试</el-button>
        </div>
        <template v-else>
          <div class="pipe" aria-label="测试资产五节点（独立统计，不代表流转守恒）">
            <div v-for="asset in assetStats" :key="asset.key" class="station" :data-asset-key="asset.key">
              <span class="st-icon" aria-hidden="true"><el-icon><component :is="ASSET_ICONS[asset.key]" /></el-icon></span>
              <span class="st-label">{{ asset.label }} <span v-if="(asset.key === 'requirements' || asset.key === 'testcases') && compactAssetStates(asset.states).some((st) => st.key === 'needs_review' && st.count > 0)" class="hot-tag">积压</span></span>
              <button
                type="button"
                class="st-total stat-num"
                :aria-label="asset.mainAria"
                :title="asset.mainTitle"
                @click="go(asset.route)"
              >{{ asset.total ?? "—" }}</button>
              <span class="st-chips">
                <button
                  v-for="st in compactAssetStates(asset.states)"
                  :key="st.key"
                  type="button"
                  class="st-chip"
                  :class="st.tone"
                  :title="st.title"
                  @click="go(st.route)"
                >{{ st.label }} {{ st.count }}</button>
              </span>
            </div>
          </div>
          <div v-if="assetsState === 'ok' && assetOverview" class="pipe-note">
            <el-icon aria-hidden="true"><InfoFilled /></el-icon>
            <span>积压集中在 需求待复核 {{ assetOverview.reviewParts[0].count }} 与 用例待复核 {{ assetOverview.reviewParts[2].count }}；已失效需求 {{ assetOverview.staleRequirements }} 需先恢复再复核。各节点独立统计，<span class="muted">不代表上下游数量相等或一一对应</span>；点击数字/状态进入对应筛选。</span>
          </div>

          <div v-if="showAssetStates && assetsState === 'ok'" class="asset-ledger" aria-label="测试资产状态分布">
            <div class="ledger-scroll">
              <table class="asset-matrix">
                <thead>
                  <tr>
                    <th scope="col">资产</th>
                    <th scope="col" class="num">总量</th>
                    <th v-for="col in ASSET_MATRIX_COLUMNS" :key="col.key" scope="col" class="num">{{ col.label }}</th>
                  </tr>
                </thead>
                <tbody>
                  <tr v-for="row in assetMatrixRows" :key="row.key" :data-asset-row="row.key">
                    <th scope="row">
                      <button type="button" class="matrix-asset-link" :aria-label="row.mainAria" :title="row.mainTitle" @click="go(row.route)">{{ row.label }}</button>
                    </th>
                    <td class="num">
                      <button
                        type="button"
                        class="matrix-num total"
                        :aria-label="`${row.label}总量 ${row.total ?? '—'}，${row.mainTitle}`"
                        :title="row.mainTitle"
                        @click="go(row.route)"
                      >{{ row.total ?? "—" }}</button>
                    </td>
                    <template v-if="row.hasStates">
                      <td v-for="col in ASSET_MATRIX_COLUMNS" :key="col.key" class="num">
                        <button
                          type="button"
                          class="matrix-num"
                          :class="row.stateByKey[col.key]?.tone"
                          :data-state-key="col.key"
                          :aria-label="row.stateByKey[col.key]?.title || `${row.label} ${col.label}`"
                          :title="row.stateByKey[col.key]?.title"
                          @click="go(row.stateByKey[col.key]?.route || row.route)"
                        >{{ row.stateByKey[col.key]?.count ?? "—" }}</button>
                      </td>
                    </template>
                    <template v-else>
                      <td v-for="col in ASSET_MATRIX_COLUMNS" :key="col.key" class="num matrix-na" title="项目与文档不按复核状态分域">—</td>
                    </template>
                  </tr>
                </tbody>
              </table>
            </div>
            <div class="ledger-notes">
              <p><b>状态含义：</b>待复核=需人工确认（未失效）；草稿=尚未进入复核（含历史 generated；未失效）；已通过=已确认并锁定（已排除失效）；已失效=依据变更或需求合并（含全部原状态，不重复计入其它列）；已驳回=人工驳回（未失效）。</p>
              <p><b>合计口径：</b>待复核 + 草稿 + 已通过 + 已驳回 + 已失效 = 总量；总量与各状态均直接取汇总接口，不在前端相加替代；已失效项需先恢复再复核。</p>
            </div>
          </div>
        </template>
      </section>

      <section class="card projects span5" aria-label="项目动态">
        <div class="card-head">
          <span class="card-title"><el-icon class="ic" aria-hidden="true"><PanelsTopLeft /></el-icon>项目动态 <span class="card-hint">资产与最近执行</span></span>
          <button type="button" class="link-btn-inline" aria-label="查看全部项目" @click="go('/projects')">全部项目<template v-if="assetsOk && assetsProjectTotal > 0"> {{ assetsProjectTotal }}</template> →</button>
        </div>
        <div v-if="projectsState === 'loading'" class="sd-loading" role="status">正在读取项目动态…</div>
        <div v-else-if="projectsState === 'error'" class="panel-error" role="alert">
          <div class="panel-error-title">项目动态加载失败</div>
          <div class="panel-error-msg">{{ sourceErrorText("projects") }}</div>
          <el-button size="small" aria-label="重试加载项目动态" @click="retryErrors">重试</el-button>
        </div>
        <template v-else>
          <div v-if="visibleProjects.length > 0" class="proj-list">
            <div v-for="project in visibleProjects" :key="project.id" class="proj-row">
              <button type="button" class="proj-name" :aria-label="projectAria(project)" :title="projectAria(project)" @click="go(projectMainRoute(project))">{{ project.name }}</button>
              <span class="proj-meta" :title="projectStatParts(project).map((part) => part.text).join(' · ')">
                <template v-for="(part, partIdx) in projectStatParts(project)" :key="`${project.id}-${partIdx}`">
                  <template v-if="partIdx > 0"> · </template>{{ part.text }}
                </template>
              </span>
              <button
                v-if="projectLatestTarget(project)"
                type="button"
                class="proj-right"
                :aria-label="`查看项目「${project.name}」最近一次执行 #${projectLatestTarget(project)!.id}`"
                :title="`项目最近一次${projectLatestTarget(project)!.kind === 'web' ? ' Web ' : '接口'}执行 #${projectLatestTarget(project)!.id}：${projectLatestTarget(project)!.label}`"
                @click="go(projectLatestTarget(project)!.route)"
              ><span class="pdot" :class="projectLatestTarget(project)!.cls" aria-hidden="true"></span>{{ projectLatestTarget(project)!.kind === "web" ? "Web" : "接口" }} #{{ projectLatestTarget(project)!.id }} {{ projectLatestTarget(project)!.label }}</button>
              <span v-else class="proj-right"><span class="pdot" aria-hidden="true"></span>未执行</span>
            </div>
            <div v-if="hiddenProjectCount > 0" class="proj-foot"><span :title="`未显示项目：${hiddenProjectNames.join('、')}`">另有 {{ hiddenProjectCount }} 个项目未显示{{ hiddenProjectNames.length ? `（${hiddenProjectNames.join('、')}）` : "" }}</span><button type="button" class="link-btn-inline" @click="go('/projects')">查看全部 →</button></div>
          </div>
          <div v-else class="proj-empty">
            <div v-if="assetsOk && assetsProjectTotalAll > 0" class="sd-empty">当前没有进行中的项目（已归档 {{ assetsProjectArchived }} 个），可到「项目管理」查看。</div>
            <div v-else class="sd-empty">还没有项目，先去「项目管理」创建。</div>
            <div class="empty-actions"><el-button size="small" @click="go('/projects')">去「项目管理」</el-button></div>
          </div>
          <div v-if="e2eSummary && e2eSummary.unassigned_runs > 0" class="proj-note">
            另有 {{ e2eSummary.unassigned_runs }} 次未归属项目的 Web 记录
            <button type="button" class="link-btn-inline" @click="go('/e2e/runs?project_id=-1')">查看未归属记录</button>
          </div>
        </template>
      </section>
    </div>

    <!-- 操作记录抽屉（沿用现有能力：200 条/页 + 加载更早） -->
    <el-drawer v-model="recentDrawerVisible" title="操作记录" size="520px" class="recent-drawer">
      <div class="record-drawer">
        <div class="record-head">
          <span class="record-summary">{{ recentAllSummary }}</span>
          <button
            v-if="recentAllState === 'ok'"
            type="button"
            class="link-btn"
            aria-label="刷新操作记录"
            @click="loadRecentAll(true)"
          >刷新</button>
        </div>
        <div v-if="recentAllState === 'loading'" class="empty-hint">正在加载操作记录…</div>
        <div v-else-if="recentAllState === 'error'" class="panel-error" role="alert">
          <div class="panel-error-title">操作记录加载失败</div>
          <div class="panel-error-msg">{{ recentAllError }}</div>
          <el-button size="small" aria-label="重试加载操作记录" @click="loadRecentAll(true)">重试</el-button>
        </div>
        <div v-else-if="recentAllRows.length === 0" class="empty-hint">暂无操作记录</div>
        <div v-else class="record-list">
          <button
            v-for="row in recentAllRows"
            :key="row.key"
            type="button"
            class="record-row"
            :data-record-id="row.id"
            :aria-label="row.ariaLabel"
            :title="row.tooltip"
            @click="go(row.route)"
          >
            <span class="status-dot" :class="row.dot" aria-hidden="true"></span>
            <span class="record-main">
              <span class="record-title">{{ row.text }}</span>
              <span class="record-sub">
                <template v-if="row.reasonText">{{ row.reasonText }} · </template>{{ row.fullTime }}
              </span>
            </span>
            <span class="record-ago">{{ row.timeText }}</span>
          </button>
        </div>
        <div v-if="recentAllState === 'ok' && recentAllHasMore" class="record-more">
          <el-button size="small" :loading="recentAllLoadingMore" aria-label="加载更早操作记录" @click="loadMoreRecent">加载更早记录</el-button>
        </div>
        <p class="record-note">操作记录来自审核/编辑等审计（ReviewRecord），按时间倒序；点行打开对应对象（评测样本/业务规则等无独立详情的类型打开对应模块列表；对象已删除/不存在时目标页会提示）。接口单次最多返回 200 条，可继续加载更早记录；累计已加载全部后按钮消失。</p>
      </div>
    </el-drawer>

    <!-- 运行中任务抽屉：仅点「详情」时打开；空闲不占首屏 -->
    <el-drawer v-model="jobsDrawerVisible" title="运行中任务" size="460px" class="jobs-drawer">
      <div class="jobs-drawer-body">
        <div class="jobs-drawer-head">
          <span class="panel-hint">{{ jobsPanelHint }}</span>
          <el-button link type="primary" size="small" :loading="jobsRefreshing" aria-label="刷新任务状态" :title="refreshJobsTitle" @click="refreshJobsNow">
            <el-icon><Refresh /></el-icon> 刷新
          </el-button>
        </div>
        <div v-if="jobsState === 'loading'" class="empty-hint">正在加载任务状态…</div>
        <div v-else-if="jobsState === 'error'" class="panel-error" role="alert">
          <div class="panel-error-title">任务状态加载失败</div>
          <div class="panel-error-msg">{{ jobsError }}</div>
          <el-button size="small" aria-label="重试加载任务状态" @click="retryErrors">重试</el-button>
        </div>
        <template v-else>
          <div v-for="job in runningJobs" :key="job.id" class="job-row">
            <div class="job-head">
              <span class="job-name">{{ jobTypeLabel(job.type) }}</span>
              <span class="job-meta">
                <el-tag size="small" type="info" effect="plain">{{ jobNormLabel(job) }}</el-tag>
                #{{ job.id }}<template v-if="jobProjectName(job)"> · {{ jobProjectName(job) }}</template>
                <template v-else-if="jobProjectResolvingFor(job)"> · 解析项目中…</template>
              </span>
            </div>
            <el-progress :percentage="job.progress ?? 0" :stroke-width="6" :show-text="false" />
            <div class="job-foot">
              <span class="panel-hint">{{ job.progress ?? 0 }}% · 已运行 {{ formatElapsed(job.created_at) }}</span>
              <span class="job-actions">
                <el-button link type="primary" size="small" @click="go(jobRoute(job.type))">查看进度</el-button>
                <el-button v-if="!jobIsStalled(job) && jobNorm(job) === 'running'" link type="warning" size="small" @click="cancelRunningJob(job)">取消</el-button>
              </span>
            </div>
          </div>
          <div v-if="stalledJobs.length > 0" class="stalled-block">
            <div class="stalled-head">
              <el-icon aria-hidden="true"><Warning /></el-icon>
              <span>检测到 {{ stalledJobs.length }} 个待恢复任务：平台重启或任务进程异常退出，任务未自动完成（不会自动续跑）。</span>
            </div>
            <div v-for="job in stalledJobs" :key="job.id" class="stalled-row">
              <div class="stalled-main">
                <span class="job-name">{{ jobTypeLabel(job.type) }}</span>
                <el-tag size="small" type="danger" effect="plain">待恢复</el-tag>
                <span class="job-meta">#{{ job.id }}<template v-if="jobProjectName(job)"> · {{ jobProjectName(job) }}</template> · {{ stalledRecoveryText(job.type) }}</span>
              </div>
              <span class="job-actions">
                <el-button link type="primary" size="small" @click="go(jobRoute(job.type))">查看进度</el-button>
                <el-button
                  link
                  type="warning"
                  size="small"
                  :loading="retryingJobId === job.id"
                  :disabled="retryingJobId !== null && retryingJobId !== job.id"
                  :aria-label="`重试任务 #${job.id}`"
                  @click="retryStalledJob(job)"
                >重试</el-button>
              </span>
            </div>
          </div>
          <div v-if="runningJobs.length === 0 && stalledJobs.length === 0" class="empty-hint jobs-idle">当前没有运行中的 AI 任务。</div>
        </template>
      </div>
    </el-drawer>
  </div>
</template>


<script setup lang="ts">
import {
  Aim,
  ArrowRight,
  CircleCheck,
  CircleClose,
  Clock,
  Collection,
  CopyDocument,
  Document,
  DocumentRemove,
  Folder,
  InfoFilled,
  List,
  MagicStick,
  Medal,
  Monitor,
  PieChart,
  QuestionFilled,
  Refresh,
  Tickets,
  EditPen,
  Upload,
  Warning,
} from "@element-plus/icons-vue";
import { ElMessage, ElMessageBox, ElNotification } from "element-plus";
import { computed, markRaw, nextTick, onMounted, onUnmounted, ref, type Component } from "vue";
import { useRouter } from "vue-router";
import { Activity, History, Layers, ListTodo, PanelsTopLeft } from "lucide-vue-next";

import { getAiConfig, listCallLogs, testAiConnection } from "@/api/ai";
import {
  getDashboardSummary,
  type AssetStateCounts,
  type DashboardAnomalyApiExecution,
  type DashboardAnomalyWebRun,
  type DashboardClarifications,
  type DashboardE2E,
  type DashboardExecutionAnomalies,
  type DashboardProject,
  type DashboardSource,
  type DashboardSummary,
} from "@/api/dashboard";
import { getDocument } from "@/api/documents";
import { listE2eRuns, type E2ERun } from "@/api/e2e";
import { listExecutions, type ExecutionSummary } from "@/api/executions";
import { cancelJob, listJobs, retryJob, type Job } from "@/api/jobs";
import { getRequirement } from "@/api/requirements";
import { listReviewRecords, type ReviewRecordItem } from "@/api/reviews";
import { getTestpoint } from "@/api/testpoints";
import { formatDateTime, formatElapsed } from "@/utils/datetime";
import { reviewReasonLabel } from "@/utils/labels";
import DashboardStart from "@/components/DashboardStart.vue";
import { canStartReview, draftPath, type LaunchItem } from "@/utils/dashboardStart";

const router = useRouter();

// ---------------- 词汇映射（顶层常量块；构建期 check-status-vocab.mjs 逐键校验覆盖） ----------------
const JOB_TYPE_LABELS: Record<string, string> = {
  point_gen: "接口测试点生成",
  case_gen: "接口用例生成",
  functional_case: "功能用例生成",
  requirement_testpoint: "需求测试点生成",
  requirement_review: "需求评审",
  requirement_resplit: "需求拆分",
  requirement_testpoint_bulk: "需求测试点批量生成",
  ambiguity_review: "歧义评审",
  consistency_review: "一致性分析",
  e2e_case_draft: "功能用例转场景草稿",
  requirement_analysis: "需求分析",
};

const JOB_TYPE_ROUTES: Record<string, string> = {
  point_gen: "/documents",
  case_gen: "/documents",
  functional_case: "/testcases",
  requirement_testpoint: "/requirements",
  requirement_review: "/requirements",
  requirement_resplit: "/requirements",
  requirement_testpoint_bulk: "/requirements",
  ambiguity_review: "/documents",
  consistency_review: "/documents",
  e2e_case_draft: "/e2e/scenarios",
  requirement_analysis: "/requirements",
};

const TARGET_TYPE_LABELS: Record<string, string> = {
  requirement: "需求",
  test_point: "测试点",
  testpoint: "测试点",
  test_case: "用例",
  document: "文档",
  project: "项目",
  review_worksheet: "人工核验单",
  api_failure: "接口失败结果",
  web_failure: "Web 失败步骤",
  fixture: "隔离数据",
  ci_scope: "回归选测",
  environment: "接口环境",
  evaluation_result: "评测结果",
  e2e_environment: "Web 环境",
  e2e_scenario: "测试场景",
  e2e_suite: "测试套件",
  e2e_source_config: "源码扫描配置",
  business_rule: "业务规则",
  mixed: "评测任务",
};

const ACTION_LABELS: Record<string, string> = {
  create: "新建",
  append: "追加实测",
  link_defect: "关联缺陷",
  unlink_defect: "撤销缺陷关联",
  ci_export: "登记 CI 计划",
  ci_receipt: "登记 CI 回执",
  prepare: "准备样本",
  interrupt: "模拟中断",
  exercise: "模拟变化",
  replay: "重复送达",
  cleanup: "清理回查",
  edit: "编辑",
  update: "编辑",
  delete: "删除",
  approve: "通过",
  reject: "驳回",
  merge: "合并",
  rollback: "回滚",
  review: "评审",
  clone: "复制",
  stale: "标记失效",
  resplit: "拆分",
  resplit_reopen: "重新开放并拆分",
  revive_blocked: "阻止自动复活",
  soft_delete: "删除",
  archive: "归档",
  ownership_assign: "批量归属",
  restore: "恢复",
  batch_restore: "批量恢复",
  conflict: "发现变更冲突",
  conflict_acked: "确认冲突",
  conflict_cleared: "冲突已清除",
  reconfirm_source: "重新确认来源",
};

/** 活跃任务规范状态（唯一状态集合）：活跃判定只消费 status_norm；终态 = 非活跃且非 stalled。 */
const ACTIVE_JOB_NORMS = new Set(["pending", "running", "retrying"]);
// E2E 执行进行中状态（与后端 e2e ACTIVE_RUN_STATUSES 一致）；用数组/映射避免被「job raw 状态」门禁误判
const E2E_RUN_IN_PROGRESS = ["queued", "preparing", "running"];
const E2E_RUN_IN_PROGRESS_LABELS: Record<string, string> = { running: "执行中", queued: "排队中", preparing: "准备中" };
const E2E_RUN_STATUS_LABELS: Record<string, string> = {
  passed: "全部通过",
  failed: "执行失败",
  error: "执行异常",
  cancelled: "已取消",
  interrupted: "已中断",
  running: "执行中",
  queued: "排队中",
  preparing: "准备中",
};

const SUMMARY_SOURCE_LABELS: Record<string, string> = {
  assets: "测试资产统计",
  clarifications: "质疑点统计",
  e2e: "Web 资产统计",
  executions: "执行统计",
  projects: "项目动态",
};

const PROJECT_MAX_ROWS = 5;

// ---------------- ③ 模块 Logo 启动栏 + 资产流程节点图标（纯视觉跳转，不改数据口径） ----------------
const ASSET_ICONS: Record<string, Component> = {
  projects: markRaw(Folder),
  documents: markRaw(Document),
  requirements: markRaw(List),
  testpoints: markRaw(Aim),
  testcases: markRaw(Collection),
};

const LAUNCH_ITEMS: LaunchItem[] = [
  { key: "upload", label: "上传文档", route: "/documents?upload=1", title: "上传文档", icon: markRaw(Upload) },
  { key: "analyze", label: "AI 需求分析", route: "/requirements", title: "AI 需求分析", icon: markRaw(MagicStick) },
  { key: "web", label: "Web 自动化", route: "/e2e/suites", title: "Web 自动化", icon: markRaw(Monitor) },
  { key: "report", label: "需求覆盖报告", route: "/reports", title: "需求覆盖报告", icon: markRaw(PieChart) },
  { key: "evaluation", label: "AI 评测中心", route: "/evaluations", title: "AI 评测中心", icon: markRaw(Medal) },
];
const SLOW_POLL_MS = 60_000;
const FAST_POLL_MS = 5_000;
const EXEC_POLL_MS = 10_000;
const REFRESH_DEBOUNCE_MS = 800;
const RECENT_MERGE_WINDOW_MS = 30 * 60 * 1000;
const RECENT_MAX_ROWS_PER_OBJECT = 2;
const NOTIFICATION_OFFSET = 68;

// ---------------- 基础状态 ----------------
type LoadState = "loading" | "ok" | "error";

const summary = ref<DashboardSummary | null>(null);
const summaryState = ref<LoadState>("loading");
const summaryError = ref("");
const summaryRefreshing = ref(false);

const jobs = ref<Job[]>([]);
const jobsState = ref<LoadState>("loading");
const jobsError = ref("");
const jobsRefreshing = ref(false);
const runningJobs = ref<Job[]>([]);
const stalledJobs = ref<Job[]>([]);
const retryingJobId = ref<number | null>(null);

const aiConfig = ref<Record<string, any> | null>(null);
const aiConfigState = ref<LoadState>("loading");
const aiConfigError = ref("");
const callLogs = ref<Record<string, any>[]>([]);
const callLogsState = ref<LoadState>("loading");
const callLogsError = ref("");
const aiTest = ref<{
  state: "idle" | "testing" | "ok" | "fail";
  latency?: number;
  error?: string;
  at?: Date;
}>({ state: "idle" });

const recentRecords = ref<ReviewRecordItem[]>([]);
const recentState = ref<LoadState>("loading");
const recentError = ref("");

const apiExecutions = ref<ExecutionSummary[]>([]);
const apiExecTotal = ref(0);
const apiFeedState = ref<LoadState>("loading");
const apiFeedError = ref("");
const e2eRuns = ref<E2ERun[]>([]);
const e2eRunTotal = ref(0);
const e2eFeedState = ref<LoadState>("loading");
const e2eFeedError = ref("");
const execRefreshing = ref(false);

const retryingErrors = ref(false);
/** 资产卡默认只保留行动优先状态；完整状态矩阵按需展开。 */
const showAssetStates = ref(false);

// 完整操作记录抽屉（方案 63：展示 5 行 + 全部记录；按 200 条/页 offset 懒加载）
const recentDrawerVisible = ref(false);
const recentAllRecords = ref<ReviewRecordItem[]>([]);
const recentAllState = ref<"idle" | "loading" | "ok" | "error">("idle");
const recentAllError = ref("");
const recentAllLoadingMore = ref(false);
const recentAllHasMore = ref(false);
const recentTab = ref<"exec" | "ops">("exec");
let recentAllSeq = 0;

// 数据更新时间（方案 63）：页面最近一次成功刷新 + 各面板刷新时间
const pageUpdatedAt = ref<Date | null>(null);
const jobsUpdatedAt = ref<Date | null>(null);
const feedsUpdatedAt = ref<Date | null>(null);
function markUpdated() {
  pageUpdatedAt.value = new Date();
}

// 运行中任务的项目解析（仅对 running 任务按实体 ID 静默解析；stalled 仅读 params.project_id，守住首载请求预算）
const jobProjectIds = ref<Record<number, number>>({});
const jobProjectResolving = ref<Record<number, boolean>>({});

// ---------------- 工具函数 ----------------
function describeError(error: unknown, fallback: string): string {
  const err = error as Record<string, any> | undefined;
  const detail = err?.response?.data?.detail;
  if (typeof detail === "string" && detail.trim()) return detail.trim();
  if (detail && typeof detail === "object" && typeof detail.message === "string" && detail.message.trim()) {
    return detail.message.trim();
  }
  const status = err?.response?.status;
  if (status) return `请求失败（HTTP ${status}）`;
  if (typeof err?.message === "string" && err.message.trim()) return err.message.trim();
  return fallback;
}

function truncateText(text: string, max: number): string {
  const value = String(text || "").trim();
  if (value.length <= max) return value;
  return `${value.slice(0, Math.max(1, max - 1))}…`;
}

/** 后端时间（naive UTC 或带偏移 ISO）→ 毫秒；非法返回 0。 */
function parseBackendTime(value: unknown): number {
  if (value === null || value === undefined || value === "") return 0;
  const text = String(value);
  const normalized = /^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}/.test(text) && !/[zZ]|[+-]\d{2}:?\d{2}$/.test(text) ? `${text}Z` : text;
  const time = new Date(normalized).getTime();
  return Number.isFinite(time) ? time : 0;
}

/** 紧凑相对时间：刚刚 / N 分钟前 / N 小时前 / N 天前（<30 天）/ 具体时间；用于 chips/动态/最近操作。 */
function formatAgoText(value: unknown): string {
  const time = parseBackendTime(value);
  if (!time) return "—";
  const diff = Date.now() - time;
  if (diff < 60_000) return "刚刚";
  if (diff < 3_600_000) return `${Math.floor(diff / 60_000)} 分钟前`;
  if (diff < 86_400_000) return `${Math.floor(diff / 3_600_000)} 小时前`;
  const days = Math.floor(diff / 86_400_000);
  if (days < 30) return `${days} 天前`;
  return formatDateTime(value);
}

/** 小数比率（0.5909）→ 百分比文本（59.1%）；null/非法 → —；整数不带小数。 */
function formatRatio(rate: number | null | undefined): string {
  if (rate === null || rate === undefined || !Number.isFinite(Number(rate))) return "—";
  const pct = Math.round(Number(rate) * 1000) / 10;
  return `${pct}%`;
}

/** 本地时钟 HH:mm:ss（数据更新时间/刷新反馈；非法 → —）。 */
function formatClock(value: Date | null | undefined): string {
  if (!value || !(value instanceof Date) || Number.isNaN(value.getTime())) return "—";
  const pad = (num: number) => String(num).padStart(2, "0");
  return `${pad(value.getHours())}:${pad(value.getMinutes())}:${pad(value.getSeconds())}`;
}

/** 毫秒耗时 → 紧凑延迟文本（3746 → 3.7s；小于 1000 → Nms）。 */
function formatLatency(ms: unknown): string {
  const value = Number(ms);
  if (!Number.isFinite(value) || value <= 0) return "—";
  if (value >= 1000) return `${(value / 1000).toFixed(1)}s`;
  return `${Math.round(value)}ms`;
}

function jobTypeLabel(type: string): string {
  return JOB_TYPE_LABELS[type] || type || "未知任务";
}

function jobRoute(type: string): string {
  return JOB_TYPE_ROUTES[type] || "/requirements";
}

function targetTypeLabel(type: string): string {
  return TARGET_TYPE_LABELS[type] || type || "对象";
}

function actionVerb(action: string): string {
  return ACTION_LABELS[action] || action || "操作";
}

function go(path: string) {
  router.push(path);
}

// ---------------- 错误汇总 / 本地服务健康 / toast 合并 ----------------
const errorItems = computed<{ key: string; label: string; message: string }[]>(() => {
  const items: { key: string; label: string; message: string }[] = [];
  if (summaryState.value === "error") {
    items.push({ key: "summary", label: "汇总数据", message: summaryError.value || "加载失败" });
  } else if (summaryState.value === "ok" && summary.value) {
    for (const err of summary.value.errors || []) {
      items.push({
        key: err.source || "summary",
        label: SUMMARY_SOURCE_LABELS[err.source] || err.source || "汇总数据",
        message: err.message || "加载失败",
      });
    }
  }
  if (jobsState.value === "error") items.push({ key: "jobs", label: "任务状态", message: jobsError.value || "加载失败" });
  if (aiConfigState.value === "error") items.push({ key: "ai", label: "AI 配置", message: aiConfigError.value || "加载失败" });
  if (callLogsState.value === "error") items.push({ key: "callLogs", label: "AI 调用记录", message: callLogsError.value || "加载失败" });
  if (recentState.value === "error") items.push({ key: "recent", label: "最近操作", message: recentError.value || "加载失败" });
  if (apiFeedState.value === "error") items.push({ key: "apiFeed", label: "接口执行动态", message: apiFeedError.value || "加载失败" });
  if (e2eFeedState.value === "error") items.push({ key: "e2eFeed", label: "Web 执行动态", message: e2eFeedError.value || "加载失败" });
  return items;
});

const errorBannerTitle = computed(() => {
  const states = [summaryState.value, jobsState.value, aiConfigState.value, callLogsState.value, recentState.value, apiFeedState.value, e2eFeedState.value];
  const anyOk = states.some((state) => state === "ok");
  return `${anyOk ? "部分数据加载失败" : "数据加载失败"}（${errorItems.value.length} 项）`;
});

const coreStates = computed(() => [
  summaryState.value, jobsState.value, aiConfigState.value, callLogsState.value,
  recentState.value, apiFeedState.value, e2eFeedState.value,
]);
const hasCoreOk = computed(() => coreStates.value.some(state=>state==="ok"));
const allCoreSettledFailed = computed(() => coreStates.value.every(state=>state==="error"));

type LocalServiceState = "checking" | "ok" | "down";
const localServiceState = computed<LocalServiceState>(() => {
  if (hasCoreOk.value) return "ok";
  if (allCoreSettledFailed.value) return "down";
  return "checking";
});
const localServiceDot = computed(() => ({ checking: "running", ok: "ok", down: "fail" })[localServiceState.value]);
const localServiceText = computed(
  () =>
    ({
      checking: "本地服务 · 检测中",
      ok: "本地服务正常",
      down: "本地服务不可达",
    })[localServiceState.value],
);
const localServiceHint = computed(() => {
  if (localServiceState.value === "ok") return "本地服务 127.0.0.1 正常：页面数据请求已得到响应（据此判断服务可用；不额外发 /api/ping）";
  if (localServiceState.value === "down") return `所有数据请求均失败，请确认 ${window.location.host} 的本地服务已启动后重试`;
  return "正在检测本地服务…";
});

let lastToastSignature = "";
function notifyErrors(force = false) {
  const items = errorItems.value;
  if (items.length === 0) {
    lastToastSignature = "";
    return;
  }
  const signature = items.map((item) => `${item.key}:${item.message}`).sort().join("|");
  if (!force && signature === lastToastSignature) return;
  lastToastSignature = signature;
  const labels = [...new Set(items.map((item) => item.label))];
  // 方案 71：全部核心源都失败时不得再写「部分数据加载失败…其余区块已保留」；与错误条标题「数据加载失败」一致
  const message =
    items.length === 1
      ? `数据加载失败：${labels[0]}（${truncateText(items[0].message, 80)}）`
      : allCoreSettledFailed.value
        ? `数据加载失败：${labels.join("、")}；请确认本地服务已启动后重试`
        : `部分数据加载失败：${labels.join("、")}，其余区块已保留；可在页面顶部查看明细并重试`;
  ElMessage.error({ message, duration: 6000, showClose: true });
}

// ---------------- summary 各源状态 ----------------
function sourceError(source: DashboardSource): string {
  if (summaryState.value === "error") return summaryError.value || "加载失败";
  if (summaryState.value !== "ok") return "";
  const found = (summary.value?.errors || []).find((item) => item.source === source);
  return found?.message || "";
}

function sourceErrorText(source: DashboardSource): string {
  return sourceError(source) || "加载失败";
}

function sourceState(source: DashboardSource): LoadState {
  if (summaryState.value === "loading") return "loading";
  if (summaryState.value === "error") return "error";
  if (sourceError(source)) return "error";
  const value = summary.value ? (summary.value as unknown as Record<string, unknown>)[source] : null;
  return value === null || value === undefined ? "error" : "ok";
}

const assetsState = computed<LoadState>(() => sourceState("assets"));
const clarState = computed<LoadState>(() => sourceState("clarifications"));
const e2eState = computed<LoadState>(() => sourceState("e2e"));
const execState = computed<LoadState>(() => sourceState("executions"));
const projectsState = computed<LoadState>(() => sourceState("projects"));

const assetsOk = computed(() => assetsState.value === "ok");
/** 「全部项目」入口与 /projects 列表同口径（仅非归档）；归档数只在资产卡提示中单列。 */
const assetsProjectTotal = computed(() => (assetsOk.value ? summary.value?.assets?.projects?.active ?? 0 : 0));
const assetsProjectTotalAll = computed(() => (assetsOk.value ? summary.value?.assets?.projects?.total ?? 0 : 0));
const assetsProjectArchived = computed(() => Math.max(0, assetsProjectTotalAll.value - assetsProjectTotal.value));
const clarOk = computed(() => clarState.value === "ok");
const e2eOk = computed(() => e2eState.value === "ok");
const projectsOk = computed(() => projectsState.value === "ok");
/** 方案 71：全量执行异常判定（服务端）；缺失时回退到执行 feed 推导（兼容旧后端）。 */
const execAnomalies = computed<DashboardExecutionAnomalies | null>(() => {
  if (execState.value !== "ok") return null;
  return summary.value?.executions?.anomalies ?? null;
});

const windowDays = computed(() => summary.value?.window_days ?? 30);

const projectsList = computed<DashboardProject[]>(() => {
  if (projectsState.value !== "ok") return [];
  return summary.value?.projects || [];
});
const e2eSummary = computed<DashboardE2E | null>(() => (e2eOk.value ? summary.value?.e2e || null : null));

const projectNameById = computed<Record<number, string>>(() => {
  const map: Record<number, string> = {};
  for (const project of projectsList.value) map[project.id] = project.name;
  return map;
});

// ---------------- 欢迎区：日期 / 本地服务 / AI 三态 / 任务 ----------------
const greeting = computed(() => {
  const hour = new Date().getHours();
  if (hour < 6) return "凌晨好";
  if (hour < 12) return "上午好";
  if (hour < 14) return "中午好";
  if (hour < 18) return "下午好";
  return "晚上好";
});
const todayFullText = computed(() => {
  const date = new Date();
  const weekdays = ["日", "一", "二", "三", "四", "五", "六"];
  return `${date.getFullYear()}年${date.getMonth() + 1}月${date.getDate()}日 · 星期${weekdays[date.getDay()]}`;
});
/** 日期 chip 用紧凑格式（年份放 title），避免欢迎行在 1366/1440 折行。 */
const todayText = computed(() => {
  const date = new Date();
  const weekdays = ["日", "一", "二", "三", "四", "五", "六"];
  return `${date.getMonth() + 1}月${date.getDate()}日 · 周${weekdays[date.getDay()]}`;
});

const aiConfigured = computed<boolean | null>(() => {
  if (aiConfigState.value !== "ok") return null;
  return Boolean(aiConfig.value?.has_key);
});
const aiTesting = computed(() => aiTest.value.state === "testing");
const aiActionTitle = computed(() => {
  const tested = aiTest.value.at ? `；上次手动检测 ${formatClock(aiTest.value.at)}` : "";
  return `检测 AI 连接（真实调用模型一次）${tested}；手动结果仅当前页面会话有效，刷新后以最近调用为准`;
});

interface AiStatus {
  kind:
    | "checking"
    | "unknown"
    | "unconfigured"
    | "testing"
    | "verified"
    | "test_failed"
    | "calls_loading"
    | "calls_unknown"
    | "unverified"
    | "ok"
    | "cache_hit"
    | "failed"
    | "call_empty"
    | "call_schema";
  text: string;
  dot: "ok" | "fail" | "warn" | "running" | "neutral";
  hint: string;
}

const aiStatus = computed<AiStatus>(() => {
  if (aiConfigState.value === "loading") {
    return { kind: "checking", text: "AI 状态检测中", dot: "running", hint: "正在读取 AI 配置…" };
  }
  if (aiConfigState.value === "error") {
    return {
      kind: "unknown",
      text: "AI 状态未知",
      dot: "warn",
      hint: `AI 配置读取失败，无法判断是否已配置：${aiConfigError.value || "加载失败"}`,
    };
  }
  if (aiConfigured.value === false) {
    return {
      kind: "unconfigured",
      text: "AI 模型未配置",
      dot: "warn",
      hint: "本机可生成测试准备单。使用模型分析文档或补充追问前，请先配置 API Key。",
    };
  }
  if (aiTest.value.state === "testing") {
    return { kind: "testing", text: "AI 连接检测中…", dot: "running", hint: "正在真实调用模型检测连接" };
  }
  if (aiTest.value.state === "ok") {
    return {
      kind: "verified",
      text: "AI 连接正常 · 实测通过",
      dot: "ok",
      hint: `手动检测通过（${formatClock(aiTest.value.at)}），实测延迟 ${formatLatency(aiTest.value.latency)}；配置存在 ≠ 连接正常，以真实调用结果为准；手动结果仅当前页面会话有效`,
    };
  }
  if (aiTest.value.state === "fail") {
    return {
      kind: "test_failed",
      text: "AI 连接异常 · 检测未通过",
      dot: "fail",
      hint: `手动检测未通过（${formatClock(aiTest.value.at)}）：${aiTest.value.error || "未知原因"}；可点「检测连接」重试`,
    };
  }
  if (callLogsState.value === "loading") {
    return { kind: "calls_loading", text: "AI 已配置 · 调用状态检测中", dot: "running", hint: "正在读取 AI 调用记录…" };
  }
  if (callLogsState.value === "error") {
    return {
      kind: "calls_unknown",
      text: "AI 已配置 · 调用状态未知",
      dot: "warn",
      hint: `AI 调用记录加载失败，无法判断最近一次调用是否成功：${callLogsError.value || "加载失败"}`,
    };
  }
  const latest = callLogs.value[0];
  if (!latest) {
    return {
      kind: "unverified",
      text: "AI 已配置 · 尚未验证连接",
      dot: "warn",
      hint: "配置存在 ≠ 连接正常：仅当最近一次真实调用成功或手动检测通过时，才显示「连接正常」；可点「检测连接」实测。",
    };
  }
  const callTime = formatAgoText(latest.created_at);
  const callAt = formatDateTime(latest.created_at);
  const callStatus = String(latest.status || "");
  if (callStatus === "ok") {
    return {
      kind: "ok",
      text: `AI 连接正常 · 最近调用成功（${callTime}）`,
      dot: "ok",
      hint: `最近调用：${callAt}（成功，耗时 ${formatLatency(latest.latency_ms)}）；配置存在 ≠ 连接正常，以最近一次真实调用结果为准。`,
    };
  }
  if (callStatus === "cache_hit") {
    return {
      kind: "cache_hit",
      text: `AI 缓存命中 · 未验证连接（${callTime}）`,
      dot: "warn",
      hint: `最近调用：${callAt} 命中缓存，未实际请求模型，不能据此确认连接正常；可点「检测连接」真实检测。`,
    };
  }
  if (callStatus === "empty") {
    return {
      kind: "call_empty",
      text: `AI 调用异常 · 最近返回为空（${callTime}）`,
      dot: "fail",
      hint: `最近调用：${callAt} 模型返回空内容（empty），未得到有效响应；配置存在 ≠ 连接正常。`,
    };
  }
  if (callStatus === "schema_invalid") {
    return {
      kind: "call_schema",
      text: `AI 调用异常 · 最近响应格式不符（${callTime}）`,
      dot: "fail",
      hint: `最近调用：${callAt} 返回内容未通过结构校验（schema_invalid）；配置存在 ≠ 连接正常。`,
    };
  }
  return {
    kind: "failed",
    text: `AI 连接异常 · 最近调用失败（${callTime}）`,
    dot: "fail",
    hint: `最近调用失败：${callAt}（状态 ${callStatus || "error"}）；配置存在 ≠ 连接正常；可点「检测连接」重试。`,
  };
});

/** AI 延迟：手动实测优先；否则取最近一次成功调用的 latency_ms；无成功调用显示「—」并解释。 */
const aiLatencyInfo = computed<{ show: boolean; label: string; text: string; hint: string }>(() => {
  if (aiConfigState.value !== "ok" || aiConfigured.value !== true) {
    return { show: false, label: "延迟", text: "—", hint: "AI 未配置或状态未知，暂无法读取延迟" };
  }
  if (aiTest.value.state === "testing") {
    return { show: true, label: "延迟", text: "检测中…", hint: "正在真实调用模型检测连接，完成后显示实测延迟" };
  }
  if (aiTest.value.state === "ok") {
    return {
      show: true,
      label: "实测延迟",
      text: formatLatency(aiTest.value.latency),
      hint: `手动检测于 ${formatClock(aiTest.value.at)} 的真实调用耗时；手动结果仅当前页面会话有效，刷新后以最近调用为准`,
    };
  }
  if (aiTest.value.state === "fail") {
    return {
      show: true,
      label: "延迟",
      text: "—",
      hint: `手动检测未通过（${formatClock(aiTest.value.at)}），无可用延迟；可重试检测`,
    };
  }
  if (callLogsState.value !== "ok") {
    return { show: true, label: "延迟", text: "—", hint: "调用记录尚未就绪或加载失败，暂无法读取最近成功调用延迟" };
  }
  const real = callLogs.value.find((item) => item.status === "ok" && Number(item.latency_ms) > 0);
  if (real) {
    const latest = callLogs.value[0];
    const latestOk = latest && latest.status === "ok";
    return {
      show: true,
      label: latestOk ? "延迟" : "上次成功延迟",
      text: formatLatency(real.latency_ms),
      hint: `取自最近一次成功调用（${formatDateTime(real.created_at)}，模型 ${real.model || "—"}）；延迟为模型调用耗时${
        latestOk ? "" : "，最近一次调用并非成功态"
      }`,
    };
  }
  return { show: true, label: "延迟", text: "—", hint: "暂无最近成功调用延迟；可点「检测连接」实测" };
});

// 数据更新时间 / 刷新说明（方案 63：P1-10）
const dataUpdatedText = computed(() => formatClock(pageUpdatedAt.value));
const dataUpdatedHint = computed(() => {
  if (!pageUpdatedAt.value) return "页面数据尚未成功刷新；加载失败时不会伪装为最新";
  const parts = [`页面数据最近一次成功刷新：${formatDateTime(pageUpdatedAt.value)}`];
  if (summary.value?.generated_at) parts.push(`汇总数据生成于：${formatDateTime(summary.value.generated_at)}`);
  parts.push("自动刷新：运行中任务 5 秒、运行中执行 10 秒、其余 60 秒；手动刷新只更新对应区块");
  return parts.join("；");
});

const jobsChipText = computed(() => {
  if (jobsState.value === "loading") return "任务状态检测中";
  if (jobsState.value === "error") return "任务状态未知";
  const running = runningJobs.value.length;
  const stalled = stalledJobs.value.length;
  if (running > 0 && stalled > 0) return `运行中 ${running} · 待恢复 ${stalled} 个任务`;
  if (running > 0) return `运行中任务 ${running}`;
  if (stalled > 0) return `待恢复任务 ${stalled}`;
  return "运行中任务 0";
});
const jobsChipDot = computed(() => {
  if (jobsState.value === "loading") return "running";
  if (jobsState.value === "error") return "fail";
  if (runningJobs.value.length > 0) return "running";
  if (stalledJobs.value.length > 0) return "fail";
  return "neutral";
});
const jobsChipHint = computed(() => {
  if (jobsState.value === "error") return "任务状态加载失败，无法确认是否有运行中任务";
  if (stalledJobs.value.length > 0) {
    return `检测到 ${stalledJobs.value.length} 个可能已中断的任务（平台重启/进程异常退出），可在「运行中任务」面板重试`;
  }
  if (runningJobs.value.length > 0) return "有任务正在运行，5 秒自动刷新；可点「刷新」立即更新";
  return "当前没有运行中的 AI 任务；可点「刷新」重新检查";
});
const jobsPanelHint = computed(() => {
  if (jobsState.value === "error") return `任务状态刷新失败${jobsUpdatedAt.value ? `；上次成功 ${formatClock(jobsUpdatedAt.value)}` : ""}`;
  if (jobsState.value === "loading") return "正在加载任务状态…";
  if (runningJobs.value.length > 0) return `5 秒自动刷新 · 更新于 ${formatClock(jobsUpdatedAt.value)}`;
  if (stalledJobs.value.length > 0) return `待恢复任务可手动重试 · 更新于 ${formatClock(jobsUpdatedAt.value)}`;
  return `更新于 ${formatClock(jobsUpdatedAt.value)}`;
});
const refreshJobsTitle = computed(
  () => `刷新任务状态${jobsUpdatedAt.value ? `；上次刷新 ${formatClock(jobsUpdatedAt.value)}` : ""}`,
);

async function checkAiConnection() {
  if (aiTest.value.state === "testing") return;
  aiTest.value = { state: "testing" };
  try {
    const result = await testAiConnection();
    aiTest.value = result.ok
      ? { state: "ok", latency: result.latency_ms, at: new Date() }
      : { state: "fail", error: result.error || "检测未通过", at: new Date() };
    if (!result.ok) ElMessage.warning(`AI 连接检测未通过：${result.error || "未知原因"}`);
  } catch (error) {
    aiTest.value = { state: "fail", error: describeError(error, "检测请求失败"), at: new Date() };
    ElMessage.warning("AI 连接检测请求失败，请检查本地服务或网络后重试");
  }
}

// ---------------- 测试资产：流程条 + 状态矩阵 + 口径（字段全部来自 summary.assets，不前端重算） ----------------
interface AssetStateItem {
  key: string;
  label: string;
  count: number;
  tone: string;
  route: string;
  title: string;
}
interface AssetCard {
  key: string;
  label: string;
  total: number | null;
  route: string;
  mainAria: string;
  mainTitle: string;
  states: AssetStateItem[];
}
interface AssetMatrixRow extends AssetCard {
  hasStates: boolean;
  stateByKey: Record<string, AssetStateItem>;
}

/** 默认只展示行动优先状态；完整分布由「全部状态」矩阵展开（含 0）。 */
const ASSET_STATE_PRIORITY = ["needs_review", "stale", "approved", "draft", "rejected"];
const ASSET_MATRIX_COLUMNS: { key: string; label: string }[] = [
  { key: "needs_review", label: "待复核" },
  { key: "draft", label: "草稿" },
  { key: "approved", label: "已通过" },
  { key: "stale", label: "已失效" },
  { key: "rejected", label: "已驳回" },
];

const REQUIREMENT_STATE_ROUTES: Record<string, string> = {
  needs_review: "/requirements?review_status=needs_review&stale=0&project_id=0",
  approved: "/requirements?review_status=approved&stale=0&project_id=0",
  draft: "/requirements?review_status=draft&stale=0&project_id=0",
  stale: "/requirements?review_status=all&stale=1&project_id=0",
  rejected: "/requirements?review_status=rejected&stale=0&project_id=0",
};
const TESTPOINT_STATE_ROUTES: Record<string, string> = {
  needs_review: "/testpoints?review_status=needs_review&stale=0&project_id=0",
  approved: "/testpoints?review_status=approved&stale=0&project_id=0",
  draft: "/testpoints?review_status=draft&stale=0&project_id=0",
  stale: "/testpoints?review_status=all&stale=1&project_id=0",
  rejected: "/testpoints?review_status=rejected&stale=0&project_id=0",
};
const TESTCASE_STATE_ROUTES: Record<string, string> = {
  needs_review: "/testcases?status=needs_review&stale=0&project_id=0",
  approved: "/testcases?status=approved&stale=0&project_id=0",
  draft: "/testcases?status=draft&stale=0&project_id=0",
  stale: "/testcases?status=all&stale=1&project_id=0",
  rejected: "/testcases?status=rejected&stale=0&project_id=0",
};

const ASSET_PLACEHOLDERS: AssetCard[] = [
  { key: "projects", label: "项目", total: null, route: "/projects", mainAria: "项目，查看全部项目", mainTitle: "查看全部项目", states: [] },
  { key: "documents", label: "文档", total: null, route: "/documents?project_id=0", mainAria: "文档，查看全部项目文档", mainTitle: "查看全部项目文档", states: [] },
  { key: "requirements", label: "需求", total: null, route: "/requirements?review_status=all&project_id=0", mainAria: "需求，查看全部需求", mainTitle: "查看全部需求（全部项目、全部复核状态）", states: [] },
  { key: "testpoints", label: "测试点", total: null, route: "/testpoints?review_status=all&project_id=0", mainAria: "测试点，查看全部测试点", mainTitle: "查看全部测试点（全部项目、全部复核状态）", states: [] },
  { key: "testcases", label: "用例", total: null, route: "/testcases?status=all&project_id=0", mainAria: "用例，查看全部用例", mainTitle: "查看全部用例（全部项目、全部复核状态）", states: [] },
];

/** 首屏行动优先：待复核 → 已失效 → 草稿 → 已通过 → 已驳回；最多 2 个、不展示 0。 */
function compactAssetStates(states: AssetStateItem[]): AssetStateItem[] {
  const byKey = new Map(states.map((state) => [state.key, state]));
  return ASSET_STATE_PRIORITY.map((key) => byKey.get(key))
    .filter((state): state is AssetStateItem => Boolean(state && state.count > 0))
    .slice(0, 2);
}

function staleBreakdownText(counts: AssetStateCounts): string {
  const parts: string[] = [];
  if (counts.needs_review_stale > 0) parts.push(`${counts.needs_review_stale} 待复核`);
  if (counts.draft_stale > 0) parts.push(`${counts.draft_stale} 草稿`);
  if (counts.approved_stale > 0) parts.push(`${counts.approved_stale} 已通过`);
  if (counts.rejected_stale > 0) parts.push(`${counts.rejected_stale} 已驳回`);
  return parts.length > 0 ? parts.join(" + ") : "无明细";
}

/**
 * 状态口径（方案 60 已定，方案 63 只做可视化）：
 * - 待复核/草稿/已通过/已驳回：均未失效（stale=false）；
 * - 已失效：stale=true 的全部记录（覆盖原状态），不再计入其它列；
 * - 已通过已排除失效（approved_stale 仅在已失效明细中体现）；草稿含历史 generated；
 * - 四列非失效状态 + 已失效 = 总量；总量与各列均直接取 API，不在前端相加替代。
 */
function buildAssetStates(counts: AssetStateCounts, routes: Record<string, string>): AssetStateItem[] {
  const staleBreakdown = staleBreakdownText(counts);
  const defs: { key: string; label: string; count: number; tone: string; title: string }[] = [
    {
      key: "needs_review",
      label: "待复核",
      count: counts.needs_review,
      tone: counts.needs_review > 0 ? "warn" : "neutral",
      title: `待复核（未失效）${counts.needs_review} 条；需人工确认`,
    },
    {
      key: "draft",
      label: "草稿",
      count: counts.draft,
      tone: "neutral",
      title: `草稿（未失效，含历史 generated）${counts.draft} 条；尚未进入复核`,
    },
    {
      key: "approved",
      label: "已通过",
      count: counts.approved,
      tone: "ok",
      title: `已通过（已排除失效）${counts.approved} 条；已人工确认并锁定`,
    },
    {
      key: "stale",
      label: "已失效",
      count: counts.stale_total,
      tone: counts.stale_total > 0 ? "danger" : "neutral",
      title: `已失效 ${counts.stale_total} 条${staleBreakdown !== "无明细" ? `（${staleBreakdown}）` : ""}；覆盖全部原状态，需先恢复再复核`,
    },
    {
      key: "rejected",
      label: "已驳回",
      count: counts.rejected,
      tone: "neutral",
      title: `已驳回（未失效）${counts.rejected} 条；不进入下游`,
    },
  ];
  return defs.map((def) => {
    const route = routes[def.key] || "";
    return { ...def, route, title: `${def.title}${route ? "（点击查看筛选结果）" : ""}` };
  });
}

const assetStats = computed<AssetCard[]>(() => {
  if (assetsState.value === "loading") return ASSET_PLACEHOLDERS;
  const assets = summary.value?.assets;
  if (assetsState.value !== "ok" || !assets) return [];
  const projects = assets.projects || { total: 0, active: 0 };
  const archivedProjects = Math.max(0, (projects.total || 0) - (projects.active || 0));
  const documents = assets.documents || { total: 0 };
  return [
    {
      key: "projects",
      label: "项目",
      // 与 /projects 列表同口径（列表仅非归档）；归档数放 title 说明，避免数字与落点不一致
      total: projects.active,
      route: "/projects",
      mainAria: `项目 ${projects.active} 个，查看全部项目${archivedProjects ? `（另有归档 ${archivedProjects} 个）` : ""}`,
      mainTitle: archivedProjects
        ? `查看全部项目（进行中 ${projects.active} 个；另有归档 ${archivedProjects} 个不在列表）`
        : `查看全部项目（进行中 ${projects.active} 个）`,
      states: [],
    },
    {
      key: "documents",
      label: "文档",
      total: documents.total,
      route: "/documents?project_id=0",
      mainAria: `文档 ${documents.total} 份，查看全部项目文档`,
      mainTitle: "查看全部项目文档（全部项目视图）",
      states: [],
    },
    {
      key: "requirements",
      label: "需求",
      total: assets.requirements.total,
      route: "/requirements?review_status=all&project_id=0",
      mainAria: `需求 ${assets.requirements.total} 条，查看全部需求`,
      mainTitle: "查看全部需求（全部项目、全部复核状态）",
      states: buildAssetStates(assets.requirements, REQUIREMENT_STATE_ROUTES),
    },
    {
      key: "testpoints",
      label: "测试点",
      total: assets.testpoints.total,
      route: "/testpoints?review_status=all&project_id=0",
      mainAria: `测试点 ${assets.testpoints.total} 条，查看全部测试点`,
      mainTitle: "查看全部测试点（全部项目、全部复核状态）",
      states: buildAssetStates(assets.testpoints, TESTPOINT_STATE_ROUTES),
    },
    {
      key: "testcases",
      label: "用例",
      total: assets.testcases.total,
      route: "/testcases?status=all&project_id=0",
      mainAria: `用例 ${assets.testcases.total} 条，查看全部用例`,
      mainTitle: "查看全部用例（全部项目、全部复核状态）",
      states: buildAssetStates(assets.testcases, TESTCASE_STATE_ROUTES),
    },
  ];
});

const assetMatrixRows = computed<AssetMatrixRow[]>(() =>
  assetStats.value.map((asset) => {
    const stateByKey: Record<string, AssetStateItem> = {};
    for (const state of asset.states) stateByKey[state.key] = state;
    return { ...asset, hasStates: asset.states.length > 0, stateByKey };
  }),
);

/**
 * 资产状态概览（测试资产卡底部）：
 * - 待复核资产总量 = 需求/测试点/用例的「未失效待复核」之和（与流程节点与各资产页 needs_review 同源）；
 * - 已失效需求 = requirements.stale_total（覆盖原状态的失效需求）；
 * - 草稿用例 = testcases.draft（未失效草稿，含历史 generated）。
 * 全部来自 summary.assets 既有字段，不新增接口；字段缺失时返回 null（不显示概览、不推算）。
 */
interface AssetOverviewPart {
  key: string;
  label: string;
  count: number;
  route: string;
  aria: string;
}
const assetOverview = computed<{
  reviewTotal: number;
  reviewParts: AssetOverviewPart[];
  staleRequirements: number;
  staleRoute: string;
  draftTestcases: number;
  draftRoute: string;
} | null>(() => {
  if (assetsState.value !== "ok") return null;
  const a = summary.value?.assets;
  const req = a?.requirements;
  const tp = a?.testpoints;
  const tc = a?.testcases;
  if (!req || !tp || !tc) return null;
  const counts = [req.needs_review, tp.needs_review, tc.needs_review, req.stale_total, tc.draft];
  if (!counts.every((n) => typeof n === "number" && Number.isFinite(n))) return null;
  const reviewParts: AssetOverviewPart[] = [
    { key: "requirements", label: "需求", count: req.needs_review, route: REQUIREMENT_STATE_ROUTES.needs_review, aria: `查看待复核需求 ${req.needs_review} 条` },
    { key: "testpoints", label: "测试点", count: tp.needs_review, route: TESTPOINT_STATE_ROUTES.needs_review, aria: `查看待复核测试点 ${tp.needs_review} 条` },
    { key: "testcases", label: "用例", count: tc.needs_review, route: TESTCASE_STATE_ROUTES.needs_review, aria: `查看待复核用例 ${tc.needs_review} 条` },
  ];
  return {
    reviewTotal: req.needs_review + tp.needs_review + tc.needs_review,
    reviewParts,
    staleRequirements: req.stale_total,
    staleRoute: REQUIREMENT_STATE_ROUTES.stale,
    draftTestcases: tc.draft,
    draftRoute: TESTCASE_STATE_ROUTES.draft,
  };
});

// ---------------- 统一待处理工作区：优先推荐 + 其余待办（同一 workItems；同一事项只渲染一次） ----------------
type WorkGroupKey = "review" | "governance" | "next";
type WorkTone = "danger" | "warn" | "info" | "neutral";
interface WorkMetaItem {
  text: string;
  route?: string;
  title?: string;
}
interface WorkItem {
  key: string;
  group: WorkGroupKey;
  /** 问题（标题） */
  title: string;
  count: number;
  /** 主数字前缀（治理项=问题总量；引导项=当前/可执行） */
  countPrefix?: string;
  countUnit: string;
  countText: string;
  /** 影响（从既有业务语义派生，不编造） */
  impact: string;
  tone: WorkTone;
  icon: Component;
  actionLabel: string;
  actionRoute: string;
  actionAria: string;
  meta: WorkMetaItem[];
  priority: number;
  /** 悬停补充：数量口径、分域、来源与操作目标 */
  titleAttr: string;
}
interface WorkErrorRow {
  key: string;
  group: WorkGroupKey;
  title: string;
  message: string;
}

const GOV_KINDS: { kind: string; label: string; icon: Component; impact: string }[] = [
  { kind: "general", label: "信息不足/待确认", icon: markRaw(InfoFilled), impact: "需求信息不足或需业务确认，未澄清前不宜继续细化用例" },
  { kind: "duplicate", label: "疑似重复质疑点", icon: markRaw(CopyDocument), impact: "仅疑似、不自动去重；需人工确认是否合并，避免重复测试设计" },
  { kind: "incomplete", label: "不完整质疑点", icon: markRaw(DocumentRemove), impact: "信息缺失导致测试点/用例覆盖不完整，需补充确认" },
  { kind: "inconsistency", label: "不一致质疑点", icon: markRaw(Warning), impact: "与原文或规则冲突，属高风险项，需确认后修正" },
  { kind: "ambiguity", label: "歧义质疑点", icon: markRaw(QuestionFilled), impact: "表述存在多种解释，影响测试设计与预期判定" },
  { kind: "infeasible", label: "不可行质疑点", icon: markRaw(Warning), impact: "被判定为不可行，需确认是否调整范围" },
];

function workCountText(count: number, unit: string, prefix?: string): string {
  return `${prefix ? `${prefix} ` : ""}${count}${unit ? ` ${unit}` : ""}`;
}

function makeWorkItem(input: Omit<WorkItem, "countText" | "titleAttr" | "actionAria"> & { actionAria?: string; titleAttr?: string }): WorkItem {
  const countText = workCountText(input.count, input.countUnit, input.countPrefix);
  const metaText = input.meta.map((item) => item.text).join("；");
  const titleAttr =
    input.titleAttr ||
    `${input.title}：${countText}；${input.impact}${metaText ? `；${metaText}` : ""}；操作：${input.actionLabel}`;
  return {
    ...input,
    countText,
    actionAria: input.actionAria || input.actionLabel,
    titleAttr,
  };
}

/** 治理 CTA：目标页按「需求」筛选，按钮文案必须用目标页条数（对应需求数），不能拿质疑点条数冒充。 */
function govActionPresentation(kind: string, label: string, actionable: number, actionReqRaw: number | undefined, reqRaw?: number | undefined) {
  const ariaKind = kind === "general" ? "信息不足" : label;
  if (actionable <= 0) {
    // 无当前可处理项：查看该类型涉及的需求（目标页条数=需求数），按钮直接写清数量，避免「查看涉及需求」含糊。
    // 注意：label 已含「质疑点」，不可再拼「质疑点」（曾产生「不一致质疑点质疑点…」的重复 aria）。
    const reqCount = typeof reqRaw === "number" && reqRaw > 0 ? reqRaw : null;
    const base = kind === "general" ? "信息不足/待确认" : label.replace(/质疑点$/, "");
    const phrase = kind === "general" ? `${base}涉及的需求` : `${base}质疑点涉及的需求`;
    return {
      actionLabel: reqCount ? `查看 ${reqCount} 条需求` : "查看相关需求",
      actionAria: reqCount ? `查看${phrase} ${reqCount} 条` : `查看${phrase}`,
    };
  }
  if (typeof actionReqRaw === "number" && actionReqRaw > 0) {
    return { actionLabel: `去处理 ${actionReqRaw} 条需求`, actionAria: `去处理${ariaKind} ${actionReqRaw} 条需求` };
  }
  return { actionLabel: `去处理 ${actionable} 条`, actionAria: `去处理${ariaKind} ${actionable} 条` };
}

/** 治理项：同时产出 问题总量 / 涉及需求 / 当前可处理（条数与对应需求数），可处理=0 不给「去处理」。 */
function buildGovItem(
  spec: (typeof GOV_KINDS)[number],
  clar: DashboardClarifications,
): WorkItem | null {
  const isGeneral = spec.kind === "general";
  const open = isGeneral ? clar.general_open ?? 0 : clar.by_kind?.[spec.kind] ?? 0;
  if (open <= 0) return null;
  const reqRaw = isGeneral ? clar.general_requirements : clar.by_kind_requirements?.[spec.kind];
  const actionReqRaw = isGeneral
    ? clar.general_requirements_actionable
    : clar.by_kind_requirements_actionable?.[spec.kind];
  const scope = (isGeneral ? clar.general_by_scope : clar.by_kind_scope?.[spec.kind]) || {
    on_needs_review: 0,
    on_draft: 0,
    on_approved: 0,
    on_stale: 0,
  };
  const actionable = scope.on_needs_review ?? 0;
  const reqText = typeof reqRaw === "number" ? String(reqRaw) : "—";
  const actionReqText = typeof actionReqRaw === "number" ? String(actionReqRaw) : "—";
  const allRoute = `/requirements?review_status=all&clarification_kind=${spec.kind}&project_id=0`;
  const actionableRoute = `/requirements?review_status=needs_review&stale=0&clarification_kind=${spec.kind}&project_id=0`;
  // 文案按目标页条数（对应需求数，如 178 条质疑点对应 112 条需求 → 「去处理 112 条需求」）；避免点击后条数对不上
  const { actionLabel, actionAria } = govActionPresentation(spec.kind, spec.label, actionable, actionReqRaw, reqRaw);
  const actionRoute = actionable > 0 ? actionableRoute : allRoute;
  const meta: WorkMetaItem[] = [
    {
      text: `涉及 ${reqText} 条需求`,
      ...(actionable > 0
        ? { route: allRoute, title: `查看全部状态的「${spec.label}」需求（与需求页筛选同口径；同一需求可含多条质疑点）` }
        : { title: `需求页按「${spec.label}」筛选后的需求数；同一需求可含多条质疑点` }),
    },
    {
      text: `当前可处理 ${actionable} 条${typeof actionReqRaw === "number" ? `（对应 ${actionReqText} 条需求）` : ""}`,
      title: `位于待复核（非失效）需求上的开放质疑点 ${actionable} 条；对应需求页 ${actionReqText} 条需求`,
    },
  ];
  const impact =
    actionable > 0
      ? spec.impact
      : `${spec.impact}；当前无可直接处理项（位于草稿 ${scope.on_draft} / 已通过 ${scope.on_approved} / 已失效 ${scope.on_stale}）`;
  const priority = actionable > 0 ? 500 + Math.min(actionable, 99) : 200 + Math.min(open, 99);
  const scopeText = `分域（开放质疑点条数）：待复核 ${scope.on_needs_review}、草稿 ${scope.on_draft}、已通过 ${scope.on_approved}、已失效 ${scope.on_stale}`;
  return makeWorkItem({
    key: `gov-${spec.kind}`,
    group: "governance",
    title: spec.label,
    count: open,
    countPrefix: "开放质疑点",
    countUnit: "条",
    impact,
    tone: actionable > 0 ? "warn" : "neutral",
    icon: spec.icon,
    actionLabel,
    actionRoute,
    actionAria,
    meta,
    priority,
    titleAttr: `${spec.label}：开放质疑点 ${open} 条（不是待办任务数）；涉及 ${reqText} 条需求；当前可处理 ${actionable} 条（对应 ${actionReqText} 条需求）；${spec.impact}；${scopeText}；操作：${actionLabel}（目标页按需求筛选，共 ${actionable > 0 ? actionReqText : reqText} 条需求）`,
  });
}

const allWorkItems = computed<WorkItem[]>(() => {
  const items: WorkItem[] = [];
  const assets = assetsOk.value ? summary.value?.assets || null : null;
  const clar = clarOk.value ? summary.value?.clarifications || null : null;
  const e2e = e2eOk.value ? summary.value?.e2e || null : null;
  const projList = projectsOk.value ? summary.value?.projects || [] : [];
  const aiUnconfigured = aiConfigState.value === "ok" && aiConfigured.value === false;

  // 1) 空库引导（只在资产源成功时判断，失败时不误报「创建第一个项目」）
  let onboarding = false;
  if (assets) {
    if (assets.projects.total === 0) {
      onboarding = true;
      items.push(
        makeWorkItem({
          key: "next-create-project",
          group: "next",
          title: "创建第一个项目",
          count: 0,
          countPrefix: "当前",
          countUnit: "个项目",
          impact: "还没有项目；项目是文档、需求、测试点与执行资产的归属容器",
          tone: "info",
          icon: markRaw(Folder),
          actionLabel: "去创建",
          actionRoute: "/projects",
          actionAria: "去创建第一个项目",
          meta: [],
          priority: 1200,
        }),
      );
    } else if (assets.documents.total === 0) {
      onboarding = true;
      items.push(
        makeWorkItem({
          key: "next-upload-doc",
          group: "next",
          title: "上传第一份需求/接口文档",
          count: 0,
          countPrefix: "当前",
          countUnit: "份文档",
          impact: "有完整文档可上传分析。只有几句需求，也可以直接粘贴并起草准备单。",
          tone: "info",
          icon: markRaw(Upload),
          actionLabel: "去上传",
          actionRoute: "/documents?upload=1",
          actionAria: "去上传第一份文档",
          meta: [],
          priority: 1200,
        }),
      );
    } else if (assets.requirements.total === 0) {
      onboarding = true;
      const docProject = projList.find((project) => project.documents > 0);
      items.push(
        makeWorkItem({
          key: "next-analyze-doc",
          group: "next",
          title: "对需求文档进行 AI 需求分析",
          count: assets.requirements.total,
          countPrefix: "当前",
          countUnit: "条需求",
          impact: `已有 ${assets.documents.total} 份文档，尚未分析出需求${aiUnconfigured ? "；需先在「AI 配置」填写 API Key" : ""}`,
          tone: "info",
          icon: markRaw(MagicStick),
          actionLabel: "去分析",
          actionRoute: docProject ? `/requirements?project_id=${docProject.id}` : "/documents?project_id=0",
          actionAria: "去对需求文档进行 AI 需求分析",
          meta: [],
          priority: 1200,
        }),
      );
    }
  }

  // 2) 执行失败（Signal Desk：仅「当前未解决异常」进入待办；已被后续通过覆盖的历史失败不计入待办，30 天统计仍在运行脉搏/信号条）
  if (execState.value === "ok" && anomalyView.value) {
    const anomaly = anomalyView.value;
    const unresolvedCount = unresolvedAnomalies.value.length;
    const count = anomaly.degraded ? anomaly.failed : unresolvedCount;
    const countUnit = anomaly.degraded ? "次" : "项";
    const targetRoute = anomaly.id > 0 ? anomaly.route : latestFailedTarget.value?.route || (execWeb.value.failed_runs > 0 ? "/e2e/runs?project_id=0" : "/executions?project_id=0");
    const actionLabel = anomaly.degraded
      ? `查看${anomaly.kind === "api" ? "接口执行记录" : "Web 执行记录"}`
      : anomaly.kind === "api"
        ? "查看失败详情"
        : "查看失败报告";
    const impact = anomaly.degraded
      ? `执行明细加载失败，无法判定是否已被后续执行覆盖；近 ${windowDays.value} 天运行级失败 ${execRunLevel.value.failed} 次`
      : `待处理失败：${anomaly.name} #${anomaly.id}${anomaly.context ? `「${anomaly.context}」` : ""}；需要先看失败报告找原因`;
    items.push(
      makeWorkItem({
        key: "exec-failed",
        group: "review",
        title: "执行失败",
        count,
        countUnit,
        impact,
        tone: "danger",
        icon: markRaw(Warning),
        actionLabel,
        actionRoute: targetRoute,
        actionAria: actionLabel,
        meta: anomaly.degraded
          ? [{ text: `近 ${windowDays.value} 天失败 ${execRunLevel.value.failed} 次`, title: "执行动态加载失败，暂无法区分待处理失败与后来的通过" }]
          : [
              {
                text: `Web UI ${unresolvedWebCount.value} 项 · 接口 ${unresolvedApiCount.value} 项`,
                title: "待处理失败：Web 按套件最近一次执行 failed/error；接口按项目最近一次执行 status failed；后来已通过的失败不计入",
              },
            ],
        priority: 1000 + Math.min(count, 99),
        titleAttr: anomaly.degraded
          ? `执行失败：执行明细加载失败，无法区分待处理失败与后来的通过；近 ${windowDays.value} 天运行级失败 ${execRunLevel.value.failed} 次；操作：${actionLabel}`
          : `执行失败：待处理失败 ${unresolvedCount} 项（Web UI ${unresolvedWebCount.value}、接口 ${unresolvedApiCount.value}）；最新待处理：${anomaly.name} #${anomaly.id}${anomaly.context ? `「${anomaly.context}」` : ""}${anomaly.detail}；后来已通过/后来没通过的旧失败不占待办；操作：${actionLabel}`,
      }),
    );
  }

  // 3) 待复核 / 待审核（业务影响顺序：需求 → 用例 → 测试点 → Web 场景）
  if (assets && assets.requirements.needs_review > 0) {
    const count = assets.requirements.needs_review;
    items.push(
      makeWorkItem({
        key: "review-requirements",
        group: "review",
        title: "待复核需求",
        count,
        countUnit: "条",
        impact: "未复核通过将阻断下游测试设计，通过后锁定基线",
        tone: "warn",
        icon: markRaw(Document),
        actionLabel: "去复核",
        actionRoute: REQUIREMENT_STATE_ROUTES.needs_review,
        actionAria: `去复核待复核需求 ${count} 条`,
        meta: [],
        priority: 900 + Math.min(count, 99),
        titleAttr: `待复核需求 ${count} 条（未失效）；未复核通过将阻断下游测试设计；点击「去复核」进入需求页待复核筛选；另有已失效需求见「已失效资产待恢复」`,
      }),
    );
  }
  if (assets && assets.testcases.needs_review > 0) {
    const count = assets.testcases.needs_review;
    items.push(
      makeWorkItem({
        key: "review-testcases",
        group: "review",
        title: "待复核用例",
        count,
        countUnit: "条",
        impact: "未复核用例不参与执行与导出，影响验证闭环",
        tone: "warn",
        icon: markRaw(Collection),
        actionLabel: "去复核",
        actionRoute: TESTCASE_STATE_ROUTES.needs_review,
        actionAria: `去复核待复核用例 ${count} 条`,
        meta: [],
        priority: 800 + Math.min(count, 99),
        titleAttr: `待复核用例 ${count} 条（未失效）；未复核用例不参与执行与导出；点击「去复核」进入用例页待复核筛选`,
      }),
    );
  }
  if (assets && assets.testpoints.needs_review > 0) {
    const count = assets.testpoints.needs_review;
    items.push(
      makeWorkItem({
        key: "review-testpoints",
        group: "review",
        title: "待复核测试点",
        count,
        countUnit: "条",
        impact: "未确认测试点不会生成功能用例，影响测试设计覆盖",
        tone: "warn",
        icon: markRaw(Tickets),
        actionLabel: "去复核",
        actionRoute: TESTPOINT_STATE_ROUTES.needs_review,
        actionAria: `去复核待复核测试点 ${count} 条`,
        meta: [],
        priority: 700 + Math.min(count, 99),
        titleAttr: `待复核测试点 ${count} 条（未失效）；未确认测试点不会生成功能用例；点击「去复核」进入测试点页待复核筛选`,
      }),
    );
  }
  if (e2e && e2e.pending_review > 0) {
    const count = e2e.pending_review;
    const route = "/e2e/scenarios?review_status=draft&project_id=0";
    items.push(
      makeWorkItem({
        key: "review-e2e-scenarios",
        group: "review",
        title: "待审核 Web 场景",
        count,
        countUnit: "个",
        impact: "未审核场景不能加入套件执行，影响 Web 回归覆盖",
        tone: "warn",
        icon: markRaw(Monitor),
        actionLabel: "去审核",
        actionRoute: route,
        actionAria: `去审核待审核 Web 场景 ${count} 个`,
        meta: [],
        priority: 600 + Math.min(count, 99),
        titleAttr: `待审核 Web 场景 ${count} 个（全量非软删待审口径，不属 30 天窗口）；未审核场景不能加入套件执行；点击「去审核」进入场景页草稿筛选`,
      }),
    );
  }

  // 4) 资产治理：只列需要关注的项，显式区分 问题总量 / 涉及需求 / 当前可处理
  if (clar) {
    for (const spec of GOV_KINDS) {
      const item = buildGovItem(spec, clar);
      if (item) items.push(item);
    }
  }

  // 5) 资产恢复 / 回溯（保留既有入口，不重复放在需求行 meta）
  if (assets) {
    const staleReq = assets.requirements.stale_total || 0;
    const staleTp = assets.testpoints.stale_total || 0;
    const staleTc = assets.testcases.stale_total || 0;
    const staleTotal = staleReq + staleTp + staleTc;
    if (staleTotal > 0) {
      const staleTypes = [
        { key: "requirements", label: "需求", count: staleReq, route: REQUIREMENT_STATE_ROUTES.stale },
        { key: "testpoints", label: "测试点", count: staleTp, route: TESTPOINT_STATE_ROUTES.stale },
        { key: "testcases", label: "用例", count: staleTc, route: TESTCASE_STATE_ROUTES.stale },
      ]
        .filter((entry) => entry.count > 0)
        .sort((a, b) => b.count - a.count || ["requirements", "testpoints", "testcases"].indexOf(a.key) - ["requirements", "testpoints", "testcases"].indexOf(b.key));
      // 方案 71：入口必须与数量最多的类型一致（否则标题承诺「默认打开数量最多」而实际打开需求 28、忽略测试点 1015）
      const primary = staleTypes[0];
      const parts = staleTypes.map((entry) => `${entry.label} ${entry.count}`);
      items.push(
        makeWorkItem({
          key: "asset-stale",
          group: "governance",
          title: "已失效资产待恢复",
          count: staleTotal,
          countUnit: "条",
          impact: "失效资产不参与生成/执行/导出，需先恢复再复核",
          tone: "danger",
          icon: markRaw(DocumentRemove),
          actionLabel: "去恢复",
          actionRoute: primary.route,
          actionAria: `去恢复已失效资产 ${staleTotal} 条（默认打开${primary.label} ${primary.count} 条）`,
          meta: [{ text: parts.join(" · "), title: `按资产类型统计的失效行（含全部原状态）；入口默认打开数量最多的「${primary.label}」（${primary.count} 条），其它类型可在资产矩阵按「已失效」进入` }],
          priority: 450 + Math.min(staleTotal, 99),
          titleAttr: `已失效资产 ${staleTotal} 条（${parts.join("、")}）；失效覆盖全部原状态、不重复计入其它状态；不参与生成/执行/导出，需先恢复再复核；默认打开数量最多的${primary.label}（${primary.count} 条）；操作：去恢复`,
        }),
      );
    }
  }
  if (clar) {
    const backtrack = (clar.by_scope?.on_approved || 0) + (clar.general_by_scope?.on_approved || 0);
    if (backtrack > 0) {
      const approvedReq = assets?.requirements.approved;
      // 方案 71：落点精确到「已通过 + 生效中 + 存在开放质疑点」的需求（clarification_status=open 由既有后端筛选支持）；
      // 按钮按目标页需求数跳转，行主数字仍为质疑点条数，避免 103 条质疑点点进去却是 118 条已通过需求。
      const backtrackReqs = clar.by_scope_requirements?.on_approved;
      const hasReqCount = typeof backtrackReqs === "number" && backtrackReqs > 0;
      const targetRoute = hasReqCount
        ? "/requirements?review_status=approved&stale=0&clarification_status=open&project_id=0"
        : "/requirements?review_status=approved&stale=0&project_id=0";
      const meta: WorkMetaItem[] = [];
      if (typeof backtrackReqs === "number") {
        meta.push({
          text: `涉及 ${backtrackReqs} 条已通过需求`,
          title: "存在任一开放质疑点的已通过（未失效）需求数；目标页按此需求数筛选",
        });
      }
      if (typeof approvedReq === "number") {
        meta.push({
          text: `已通过需求 ${approvedReq} 条`,
          title: "全部已通过（未失效）需求数；其中仅一部分存在开放质疑点",
        });
      }
      items.push(
        makeWorkItem({
          key: "asset-backtrack",
          group: "governance",
          title: "已通过需求待回溯",
          count: backtrack,
          countPrefix: "开放质疑点",
          countUnit: "条",
          impact: hasReqCount
            ? `开放质疑点位于 ${backtrackReqs} 条已通过需求上，需逐条确认是否回溯，避免基线漂移`
            : "已通过需求上的开放质疑点需确认是否回溯，避免基线漂移",
          tone: "warn",
          icon: markRaw(Clock),
          actionLabel: hasReqCount ? `去核实 ${backtrackReqs} 条需求` : "去核实",
          actionRoute: targetRoute,
          actionAria: hasReqCount ? `去核实已通过需求待回溯 ${backtrackReqs} 条需求` : `去核实已通过需求待回溯 ${backtrack} 条`,
          meta,
          priority: 400 + Math.min(backtrack, 99),
          titleAttr: `已通过需求待回溯：开放质疑点 ${backtrack} 条（5 类 + 信息不足/待确认，位于已通过需求）${
            typeof backtrackReqs === "number" ? `，涉及 ${backtrackReqs} 条已通过需求` : ""
          }；${
            hasReqCount
              ? `目标页为「已通过 + 生效中 + 存在开放质疑点」的 ${backtrackReqs} 条需求（clarification_status=open），需逐条核实是否需要回溯；`
              : typeof approvedReq === "number"
                ? `目标页为 ${approvedReq} 条已通过需求，需逐条确认是否回溯；`
                : ""
          }开放质疑点不是待办数；操作：${
            hasReqCount ? `去核实 ${backtrackReqs} 条需求` : "去核实"
          }`,
        }),
      );
    }
  }

  // 6) 生成/执行引导（仅在非空库引导阶段）
  if (assets && !onboarding) {
    if (assets.requirements.total > 0 && assets.testpoints.total === 0) {
      items.push(
        makeWorkItem({
          key: "next-gen-testpoints",
          group: "next",
          title: "为需求生成测试点",
          count: 0,
          countPrefix: "当前",
          countUnit: "条测试点",
          impact: `已有 ${assets.requirements.total} 条需求，尚无测试点；测试设计链路未开始`,
          tone: "info",
          icon: markRaw(Aim),
          actionLabel: "去生成",
          actionRoute: "/requirements",
          actionAria: "去为需求生成测试点",
          meta: [],
          priority: 150,
        }),
      );
    }
    if (assets.testpoints.total > 0 && assets.testcases.total === 0) {
      items.push(
        makeWorkItem({
          key: "next-gen-cases",
          group: "next",
          title: "由测试点生成功能用例",
          count: 0,
          countPrefix: "当前",
          countUnit: "条用例",
          impact: `已有 ${assets.testpoints.total} 条测试点，尚无用例；用例审核与执行链路未开始`,
          tone: "info",
          icon: markRaw(Collection),
          actionLabel: "去生成",
          actionRoute: "/testpoints?project_id=0",
          actionAria: "去由测试点生成功能用例",
          meta: [],
          priority: 140,
        }),
      );
    }
    const approvedApi = assets.testcases.approved_api ?? 0;
    const apiRuns = apiFeedState.value === "ok" ? apiExecTotal.value : null;
    const webRuns = e2eFeedState.value === "ok" ? e2eRunTotal.value : null;
    if (approvedApi > 0 && apiRuns === 0 && (webRuns === 0 || webRuns === null)) {
      items.push(
        makeWorkItem({
          key: "next-run-api",
          group: "next",
          title: "执行已通过的接口用例",
          count: approvedApi,
          countPrefix: "可执行",
          countUnit: "条",
          impact: "已有已通过接口用例，尚未执行；执行后可查看结果与失败快照",
          tone: "info",
          icon: markRaw(Monitor),
          actionLabel: "去执行",
          actionRoute: "/executions",
          actionAria: "去执行已通过的接口用例",
          meta: [],
          priority: 130,
        }),
      );
    }
  }

  return items
    .map((item, index) => ({ item, index }))
    .sort((a, b) => b.item.priority - a.item.priority || a.index - b.index)
    .map((entry) => entry.item);
});

const summaryAnySourceError = computed(
  () => summaryState.value === "error" || (summaryState.value === "ok" && (summary.value?.errors || []).length > 0),
);

const WORK_ERROR_SOURCE_MAP: Record<string, { group: WorkGroupKey; title: string }> = {
  assets: { group: "review", title: "待复核资产统计加载失败" },
  executions: { group: "review", title: "失败执行统计加载失败" },
  e2e: { group: "review", title: "待审核 Web 场景统计加载失败" },
  clarifications: { group: "governance", title: "开放质疑点统计加载失败" },
};
const workErrors = computed<WorkErrorRow[]>(() => {
  if (summaryState.value !== "ok") return [];
  const rows: WorkErrorRow[] = [];
  for (const err of summary.value?.errors || []) {
    const meta = WORK_ERROR_SOURCE_MAP[err.source];
    if (meta) rows.push({ key: `work-error-${err.source}`, group: meta.group, title: meta.title, message: err.message || "加载失败" });
  }
  return rows;
});

const workTotal = computed(() => allWorkItems.value.length);

type WorkViewState = "loading" | "error" | "empty" | "ok";
const workState = computed<WorkViewState>(() => {
  if (summaryState.value === "loading") return "loading";
  if (summaryState.value === "error") return "error";
  if (allWorkItems.value.length === 0) {
    if (workErrors.value.length > 0 || summaryAnySourceError.value) return "error";
    return "empty";
  }
  return "ok";
});
const workPartialWarning = computed(
  () => workState.value === "ok" && (workErrors.value.length > 0 || summaryAnySourceError.value),
);
const workErrorTitle = computed(() =>
  summaryState.value === "error" ? "待办汇总加载失败" : "部分待办数据加载失败，暂时无法确认待办是否清空",
);
const workErrorSummary = computed(() =>
  summaryState.value === "error" ? summaryError.value || "汇总数据加载失败" : "部分数据源加载失败，请重试顶部列出的失败项",
);

// ---------------- 自动化执行：运行级 / 项级 / 分域（口径全部来自 summary.executions，不重算） ----------------
const execReady = computed(() => {
  const exec = summary.value?.executions;
  return Boolean(exec && exec.run_level && exec.item_level && exec.api && exec.web);
});
const execRunLevel = computed(
  () =>
    summary.value?.executions?.run_level || {
      runs: 0,
      terminal: 0,
      passed: 0,
      failed: 0,
      cancelled: 0,
      interrupted: 0,
      rate: null,
      denominator: "terminal_runs",
    },
);
const execItemLevel = computed(
  () => summary.value?.executions?.item_level || { passed: 0, failed: 0, rate: null, denominator: "passed+failed" },
);
const execApi = computed(
  () =>
    summary.value?.executions?.api || {
      runs: 0,
      terminal_runs: 0,
      completed_runs: 0,
      failed_runs: 0,
      cancelled_runs: 0,
      items_passed: 0,
      items_failed: 0,
      skipped: 0,
    },
);
const execWeb = computed(
  () =>
    summary.value?.executions?.web || {
      runs: 0,
      terminal_runs: 0,
      passed_runs: 0,
      failed_runs: 0,
      error_runs: 0,
      cancelled_runs: 0,
      interrupted_runs: 0,
      items_passed: 0,
      items_failed: 0,
      skipped: 0,
    },
);
const execRunningRuns = computed(() => Math.max(0, (execRunLevel.value.runs || 0) - (execRunLevel.value.terminal || 0)));
const execSkippedItems = computed(() => (execApi.value.skipped || 0) + (execWeb.value.skipped || 0));
const execExcludedNoStart = computed(() => summary.value?.executions?.excluded_no_started_at || 0);
const execItemDenominator = computed(() => (execItemLevel.value.passed || 0) + (execItemLevel.value.failed || 0));

/** 统计周期：近 N 天（由 summary.generated_at 回推，本地时区展示起止日期）。 */
const execWindowRange = computed(() => {
  const generated = parseBackendTime(summary.value?.generated_at);
  if (!generated) return "";
  const start = generated - windowDays.value * 86_400_000;
  const fmt = (ms: number) => {
    const date = new Date(ms);
    return `${date.getMonth() + 1}/${date.getDate()}`;
  };
  return `${fmt(start)}–${fmt(generated)}`;
});
/** 运行通过率环形图：轨道周长 2πr（r=50）；rate=null/0 时不画弧线。 */
const EXEC_RING_CIRCUMFERENCE = 2 * Math.PI * 50;
const execRingOffset = computed(() => {
  const rate = typeof execRunLevel.value.rate === "number" ? Math.min(1, Math.max(0, execRunLevel.value.rate)) : 0;
  return EXEC_RING_CIRCUMFERENCE * (1 - rate);
});
const execRingAria = computed(
  () =>
    `运行级通过率 ${formatRatio(execRunLevel.value.rate)}，${execRunLevel.value.passed}/${execRunLevel.value.terminal} 次终态，近 ${windowDays.value} 天`,
);
const execRunSubline = computed(() => {
  const parts = [
    `${execRunLevel.value.passed}/${execRunLevel.value.terminal} 次终态`,
    `取消 ${execRunLevel.value.cancelled}、中断 ${execRunLevel.value.interrupted} 计入`,
    `执行中 ${execRunningRuns.value} 不计入`,
  ];
  if (execExcludedNoStart.value > 0) parts.push(`缺开始时间 ${execExcludedNoStart.value} 条未计入窗口`);
  return parts.join("；");
});
function sortByStartedDesc<T extends { started_at?: string | null; id: number }>(items: T[]): T[] {
  return [...items].sort((a, b) => {
    const diff = parseBackendTime(b.started_at) - parseBackendTime(a.started_at);
    return diff !== 0 ? diff : b.id - a.id;
  });
}

/** 最近失败 Web 执行：failed/error（与 summary.web.failed_runs 同口径）。 */
const latestFailedWebRun = computed<E2ERun | null>(() => {
  if (e2eFeedState.value !== "ok") return null;
  const failed = e2eRuns.value.filter((run) => ["failed", "error"].includes(run.status));
  return sortByStartedDesc(failed)[0] || null;
});

/** 最近失败接口执行：仅 status=failed（与 summary.api.failed_runs 同口径；不含 completed+failed>0）。 */
const latestFailedApiExecution = computed<ExecutionSummary | null>(() => {
  if (apiFeedState.value !== "ok") return null;
  const failed = apiExecutions.value.filter((row) => row.status === "failed");
  return sortByStartedDesc(failed)[0] || null;
});

interface FailedTarget {
  kind: "web" | "api";
  id: number;
  route: string;
  detail: string;
  time: number;
  /** 方案 71：该失败是否已被同组后续通过覆盖（仅服务端全量判定可得；旧后端回退按历史处理） */
  covered: boolean;
}

function webAnomalyBriefToFailedTarget(run: DashboardAnomalyWebRun & { covered?: boolean }): FailedTarget {
  const failed = run.failed_count || 0;
  const errors = run.error_count || 0;
  let detail = "";
  if (failed > 0 && errors > 0) detail = `（失败 ${failed} · 异常 ${errors}）`;
  else if (errors > 0) detail = `（异常 ${errors}）`;
  else if (failed > 0) detail = `（失败 ${failed}）`;
  return {
    kind: "web",
    id: run.id,
    route: `/e2e/runs?id=${run.id}`,
    detail,
    time: parseBackendTime(run.started_at) || 0,
    covered: Boolean(run.covered),
  };
}

function apiAnomalyBriefToFailedTarget(row: DashboardAnomalyApiExecution & { covered?: boolean }): FailedTarget {
  const failed = row.failed || 0;
  return {
    kind: "api",
    id: row.id,
    route: `/executions?id=${row.id}`,
    detail: failed > 0 ? `（失败 ${failed} 项）` : "",
    time: parseBackendTime(row.started_at) || 0,
    covered: Boolean(row.covered),
  };
}

/** 运行级失败数对应的「最近失败记录」：Web failed/error 与接口 status=failed 中取最新。 */
const latestFailedTarget = computed<FailedTarget | null>(() => {
  // 方案 71：优先使用全量异常判定（不受列表 50 条限制），并携带「是否已覆盖」事实
  const anomalies = execAnomalies.value;
  if (anomalies) {
    const candidates: FailedTarget[] = [];
    if (anomalies.web.latest_failed) candidates.push(webAnomalyBriefToFailedTarget(anomalies.web.latest_failed));
    if (anomalies.api.latest_failed) candidates.push(apiAnomalyBriefToFailedTarget(anomalies.api.latest_failed));
    candidates.sort((a, b) => b.time - a.time || b.id - a.id);
    return candidates[0] || null;
  }
  const candidates: FailedTarget[] = [];
  const web = latestFailedWebRun.value;
  if (web) {
    const failed = web.failed_count || 0;
    const errors = web.error_count || 0;
    let detail = "";
    if (failed > 0 && errors > 0) detail = `（失败 ${failed} · 异常 ${errors}）`;
    else if (errors > 0) detail = `（异常 ${errors}）`;
    else if (failed > 0) detail = `（失败 ${failed}）`;
    candidates.push({
      kind: "web",
      id: web.id,
      route: `/e2e/runs?id=${web.id}`,
      detail,
      time: parseBackendTime(web.started_at) || 0,
      covered: true,
    });
  }
  const api = latestFailedApiExecution.value;
  if (api) {
    const failed = api.failed || 0;
    candidates.push({
      kind: "api",
      id: api.id,
      route: `/executions?id=${api.id}`,
      detail: failed > 0 ? `（失败 ${failed} 项）` : "",
      time: parseBackendTime(api.started_at) || 0,
      covered: true,
    });
  }
  candidates.sort((a, b) => b.time - a.time || b.id - a.id);
  return candidates[0] || null;
});

/** 最近成功执行（Web passed；接口 completed 且 failed=0），用于执行卡「最近成功」入口。 */
const latestOkWebRun = computed<E2ERun | null>(() => {
  if (e2eFeedState.value !== "ok") return null;
  return sortByStartedDesc(e2eRuns.value.filter((run) => run.status === "passed"))[0] || null;
});
const latestOkApiExecution = computed<ExecutionSummary | null>(() => {
  if (apiFeedState.value !== "ok") return null;
  return sortByStartedDesc(apiExecutions.value.filter((row) => row.status === "completed" && (row.failed || 0) === 0))[0] || null;
});
interface OkTarget {
  kind: "web" | "api";
  id: number;
  route: string;
  time: number;
}
const latestOkTarget = computed<OkTarget | null>(() => {
  // 方案 71：全量最新通过（Web passed；接口 completed 且无失败用例），不受列表 50 条限制
  const anomalies = execAnomalies.value;
  if (anomalies) {
    const candidates: OkTarget[] = [];
    if (anomalies.web.latest_passed) {
      candidates.push({
        kind: "web",
        id: anomalies.web.latest_passed.id,
        route: `/e2e/runs?id=${anomalies.web.latest_passed.id}`,
        time: parseBackendTime(anomalies.web.latest_passed.started_at) || 0,
      });
    }
    if (anomalies.api.latest_passed) {
      candidates.push({
        kind: "api",
        id: anomalies.api.latest_passed.id,
        route: `/executions?id=${anomalies.api.latest_passed.id}`,
        time: parseBackendTime(anomalies.api.latest_passed.started_at) || 0,
      });
    }
    candidates.sort((a, b) => b.time - a.time || b.id - a.id);
    return candidates[0] || null;
  }
  const candidates: OkTarget[] = [];
  const web = latestOkWebRun.value;
  if (web) candidates.push({ kind: "web", id: web.id, route: `/e2e/runs?id=${web.id}`, time: parseBackendTime(web.started_at) || 0 });
  const api = latestOkApiExecution.value;
  if (api) candidates.push({ kind: "api", id: api.id, route: `/executions?id=${api.id}`, time: parseBackendTime(api.started_at) || 0 });
  candidates.sort((a, b) => b.time - a.time || b.id - a.id);
  return candidates[0] || null;
});

/** 全部执行记录落点：当前异常/失败在接口域时去执行中心，否则去 Web 执行记录（避免 API 未解决异常点「全部」却落 Web）。 */
const allExecRoute = computed(() => {
  const anomaly = anomalyView.value;
  if (anomaly?.kind === "api") return "/executions?project_id=0";
  if (execApi.value.failed_runs > 0 && execWeb.value.failed_runs === 0) return "/executions?project_id=0";
  if (execWeb.value.runs === 0 && execApi.value.runs > 0) return "/executions?project_id=0";
  return "/e2e/runs?project_id=0";
});
/** 「全部执行记录」不再含糊：按落点明确是 Web 执行记录还是接口执行记录（平台无混合总表）。 */
const allExecLabel = computed(() => (allExecRoute.value.startsWith("/executions") ? "接口执行记录" : "Web 执行记录"));
/** 用于「查看/打开全部 + 域名」拼接：Web 前需空格（查看 Web 执行记录），接口不空格（查看接口执行记录）。 */
const allExecLabelSpaced = computed(() => (allExecLabel.value.startsWith("Web") ? ` ${allExecLabel.value}` : allExecLabel.value));
/** NOW 主按钮不再带裸编号「#2」：按钮说清动作，编号与套件名放 aria/title 与下方上下文。 */
const nowAnomalyActionLabel = computed(() => (anomalyView.value?.kind === "api" ? "查看失败详情" : "查看失败报告"));

/** 失败指标落点：最近失败记录；找不到具体记录时回退到有失败记录的域列表（带 project_id=0）。 */
const failedRoute = computed(() => {
  const target = latestFailedTarget.value;
  if (target) return target.route;
  const webFailed = execWeb.value.failed_runs || 0;
  const apiFailed = execApi.value.failed_runs || 0;
  if (webFailed > 0) return "/e2e/runs?project_id=0";
  if (apiFailed > 0) return "/executions?project_id=0";
  return "/e2e/runs?project_id=0";
});
const failedCellTitle = computed(() => {
  const target = latestFailedTarget.value;
  if (target) {
    const stateText = target.kind === "web" ? (currentWebIds.value.has(target.id) ? "待处理" : target.covered ? "后来已通过" : "后来没通过") : currentApiIds.value.has(target.id) ? "待处理" : target.covered ? "后来已通过" : "后来没通过";
    return target.kind === "web"
      ? `打开最近失败 Web 执行 #${target.id} 的报告${target.detail}（${stateText}）`
      : `打开最近失败接口执行 #${target.id} 的详情${target.detail}（${stateText}）`;
  }
  if ((execRunLevel.value.failed || 0) === 0) return "查看执行记录";
  return "打开执行记录查看最近失败";
});
const failedCellAria = computed(() => `运行级失败 ${execRunLevel.value.failed} 次，${failedCellTitle.value}`);

const feedsBothError = computed(() => apiFeedState.value === "error" && e2eFeedState.value === "error");
const feedErrorSummary = computed(() => {
  const parts: string[] = [];
  if (apiFeedState.value === "error") parts.push(`接口：${apiFeedError.value || "加载失败"}`);
  if (e2eFeedState.value === "error") parts.push(`Web：${e2eFeedError.value || "加载失败"}`);
  return parts.join("；");
});
const refreshExecTitle = computed(
  () => `刷新最近执行（接口 + Web）；${feedsUpdatedAt.value ? `上次刷新 ${formatClock(feedsUpdatedAt.value)}` : "尚未刷新成功"}`,
);

// ---------------- 项目动态（只讲项目资产状态；不再复述执行动态；保留全部项目入口与直达链接） ----------------
const visibleProjects = computed(() => projectsList.value.slice(0, PROJECT_MAX_ROWS));
const hiddenProjectCount = computed(() => Math.max(0, projectsList.value.length - PROJECT_MAX_ROWS));
const hiddenProjectNames = computed(() => projectsList.value.slice(PROJECT_MAX_ROWS).map((project) => project.name));

function projectMainRoute(project: DashboardProject): string {
  if (project.documents > 0) return `/documents?project_id=${project.id}`;
  // 仅 Web 资产 → Web 场景；仅接口执行 → 执行中心（此前误把仅接口执行项目落点写成 /e2e/scenarios）
  if (project.e2e_scenarios > 0 || project.e2e_suites > 0 || project.e2e_runs > 0) {
    return `/e2e/scenarios?project_id=${project.id}`;
  }
  if (project.executions > 0) return `/executions?project_id=${project.id}`;
  return "/projects";
}

function projectAria(project: DashboardProject): string {
  let target: string;
  if (project.documents > 0) target = "文档中心";
  else if (project.e2e_scenarios > 0 || project.e2e_suites > 0 || project.e2e_runs > 0) target = "Web 场景";
  else if (project.executions > 0) target = "执行中心（接口执行）";
  else target = "项目管理";
  // 只描述行内真实存在的行为：项目名打开主入口；最近执行按钮（若有）单独带 aria；不再虚称可直达覆盖报告等
  const extras: string[] = [];
  if (project.requirements > 0) extras.push("需求覆盖可在「执行与质量 → 需求覆盖报告」按项目查看");
  return `项目「${project.name}」：点击打开${target}${extras.length ? `；${extras.join("、")}` : ""}`;
}

interface ProjectStatPart {
  text: string;
  cls?: string;
}

/** 项目动态只显示非零指标；不再用「未含需求文档」给 Web-only 项目制造缺陷感；0 值不铺屏。 */
function projectStatParts(project: DashboardProject): ProjectStatPart[] {
  const parts: ProjectStatPart[] = [];
  const hasAny =
    project.documents > 0 ||
    project.requirements > 0 ||
    project.testpoints > 0 ||
    project.testcases > 0 ||
    project.e2e_scenarios > 0 ||
    project.e2e_suites > 0 ||
    project.e2e_runs > 0 ||
    project.executions > 0;
  if (!hasAny) return [{ text: "暂无资产", cls: "project-none" }];

  if (project.documents > 0) {
    parts.push({ text: `文档 ${project.documents}` });
    if (project.requirements === 0) {
      parts.push({ text: "需求未分析", cls: "project-none" });
    }
  }
  if (project.requirements > 0) {
    parts.push({ text: `需求 ${project.requirements}` });
    if (project.requirements_needs_review > 0) {
      parts.push({ text: `需求待复核 ${project.requirements_needs_review}`, cls: "project-pending" });
    }
    if (project.requirements_stale > 0) {
      parts.push({ text: `需求已失效 ${project.requirements_stale}`, cls: "project-stale" });
    }
  }
  if (project.testpoints > 0) {
    parts.push({ text: `测试点 ${project.testpoints}` });
    if (project.testpoints_needs_review > 0) {
      parts.push({ text: `测试点待复核 ${project.testpoints_needs_review}`, cls: "project-pending" });
    }
  }
  if (project.testcases > 0) {
    parts.push({ text: `用例 ${project.testcases}` });
    if (project.testcases_needs_review > 0) {
      parts.push({ text: `用例待复核 ${project.testcases_needs_review}`, cls: "project-pending" });
    }
  }
  if (project.e2e_scenarios > 0) {
    parts.push({ text: `Web 场景 ${project.e2e_scenarios}` });
    if (project.e2e_scenarios_draft > 0) {
      parts.push({ text: `场景待审 ${project.e2e_scenarios_draft}`, cls: "project-pending" });
    }
  }
  if (project.e2e_suites > 0) parts.push({ text: `套件 ${project.e2e_suites}` });
  // 项目行右侧已带「Web #37」域名；此处「执行 15」避免 1440 下把待复核等关键指标挤出截断
  if (project.e2e_runs > 0) parts.push({ text: `执行 ${project.e2e_runs}` });
  if (project.executions > 0) parts.push({ text: `接口执行 ${project.executions}` });
  return parts;
}

// ---------------- 最近操作（lite + 同对象 30 分钟合并 + 每对象最多 2 条；最多展示 5 行 + 全部记录抽屉） ----------------
const RECENT_VISIBLE_ROWS = 5;
const RECENT_DRAWER_PAGE_SIZE = 200;
const FEED_FETCH_SIZE = 50;

interface RecentCluster {
  objectKey: string;
  targetType: string;
  targetId: number;
  anchorTime: number;
  items: ReviewRecordItem[];
}

interface RecentRow {
  key: string;
  objectKey: string;
  text: string;
  count: number;
  reasonText: string;
  timeText: string;
  sequenceText: string;
  dot: string;
  route: string;
  ariaLabel: string;
  tooltip: string;
}

interface RecentFolded {
  objectKey: string;
  typeLabel: string;
  name: string;
  count: number;
}

interface RecentAllRow {
  key: string;
  id: number;
  text: string;
  reasonText: string;
  timeText: string;
  fullTime: string;
  dot: string;
  route: string;
  ariaLabel: string;
  tooltip: string;
}

const EDIT_LIKE_ACTIONS: string[] = ["edit", "update"];
/** 方案 71：「最近处理」只取人工审核/编辑类动作；新建、删除、标记失效、恢复、归属调整等不冒充「审核/编辑」。 */
const HANDLING_ACTIONS = new Set([
  "approve",
  "reject",
  "review",
  "edit",
  "update",
  "merge",
  "rollback",
  "resplit",
  "resplit_reopen",
  "revive_blocked",
  "conflict_acked",
  "conflict_cleared",
  "reconfirm_source",
]);

function recordTime(item: ReviewRecordItem): number {
  return parseBackendTime(item.created_at);
}

function recordName(item: ReviewRecordItem): string {
  const name = (item.name || "").trim();
  return name;
}

function recordReasonText(item: ReviewRecordItem): string {
  const reason = (item.reason || "").trim();
  if (!reason) return "";
  return reviewReasonLabel(reason);
}

function actionDotClass(action: string): string {
  const map: Record<string, string> = {
    approve: "ok",
    reconfirm_source: "ok",
    restore: "ok",
    batch_restore: "ok",
    conflict_cleared: "ok",
    reject: "fail",
    delete: "fail",
    soft_delete: "fail",
    archive: "warn",
    stale: "warn",
    resplit: "warn",
    resplit_reopen: "warn",
    revive_blocked: "warn",
    conflict_acked: "warn",
    rollback: "info",
    merge: "info",
    review: "info",
    create: "info",
    edit: "info",
    update: "info",
    clone: "info",
    ownership_assign: "info",
  };
  return map[action] || "info";
}

/**
 * 方案 71：审核/编辑记录 → 目标对象深链（目标页按 query 打开具体对象；对象不存在时由目标页提示）。
 * - 需求/测试点/用例/套件/场景/环境/文档/项目：带对象 id 定位（列表同时放开到全部项目/全部状态，避免对象被筛选隐藏）；
 * - 业务规则无独立详情页、评测样本结果无跨页对象路由：打开对应模块列表（不宣称已定位到具体对象）。
 */
function actionRouteFor(targetType: string, targetId: number): string {
  const hasId = Number.isInteger(targetId) && targetId > 0;
  switch (targetType) {
    case "e2e_scenario":
      return hasId ? `/e2e/scenarios?scenario_id=${targetId}` : "/e2e/scenarios";
    case "e2e_environment":
      return hasId ? `/e2e/environments?project_id=0&environment_id=${targetId}` : "/e2e/environments";
    case "e2e_suite":
      return hasId ? `/e2e/suites?project_id=0&suite_id=${targetId}` : "/e2e/suites";
    case "e2e_source_config":
      return "/e2e/source";
    case "environment":
      return hasId ? `/environments?project_id=0&environment_id=${targetId}` : "/environments";
    case "evaluation_result":
    case "mixed":
      return "/evaluations";
    case "project":
      return hasId ? `/projects?project_id=${targetId}` : "/projects";
    case "document":
      return hasId ? `/documents?project_id=0&document_id=${targetId}` : "/documents?project_id=0";
    case "requirement":
      return hasId
        ? `/requirements?review_status=all&project_id=0&requirement_id=${targetId}`
        : "/requirements?review_status=all&project_id=0";
    case "business_rule":
      return "/requirements?review_status=all&project_id=0";
    case "test_point":
    case "testpoint":
      return hasId ? `/testpoints?review_status=all&project_id=0&testpoint_id=${targetId}` : "/testpoints?review_status=all&project_id=0";
    case "test_case":
      return hasId ? `/testcases?status=all&project_id=0&case_id=${targetId}` : "/testcases?status=all&project_id=0";
    default:
      return "/";
  }
}

const recentAggregation = computed<{ rows: RecentRow[]; folded: RecentFolded[] }>(() => {
  const items = [...recentRecords.value].sort((a, b) => {
    const diff = recordTime(b) - recordTime(a);
    return diff !== 0 ? diff : b.id - a.id;
  });
  const clusters: RecentCluster[] = [];
  for (const item of items) {
    const objectKey = `${item.target_type}:${item.target_id}`;
    const time = recordTime(item);
    const anchor = clusters.find(
      (cluster) =>
        cluster.objectKey === objectKey && cluster.anchorTime > 0 && time > 0 && cluster.anchorTime - time <= RECENT_MERGE_WINDOW_MS,
    );
    if (anchor) {
      anchor.items.push(item);
    } else {
      clusters.push({ objectKey, targetType: item.target_type, targetId: item.target_id, anchorTime: time, items: [item] });
    }
  }

  // 每对象最多保留 2 条（最新 2 个簇），其余折叠为「该对象还有 N 条操作」
  const byObject = new Map<string, RecentCluster[]>();
  for (const cluster of clusters) {
    if (!byObject.has(cluster.objectKey)) byObject.set(cluster.objectKey, []);
    byObject.get(cluster.objectKey)!.push(cluster);
  }
  const kept: RecentCluster[] = [];
  const folded: RecentFolded[] = [];
  for (const [objectKey, list] of byObject) {
    const sorted = [...list].sort((a, b) => b.anchorTime - a.anchorTime);
    kept.push(...sorted.slice(0, RECENT_MAX_ROWS_PER_OBJECT));
    const hidden = sorted.slice(RECENT_MAX_ROWS_PER_OBJECT);
    if (hidden.length > 0) {
      const hiddenCount = hidden.reduce((sum, cluster) => sum + cluster.items.length, 0);
      const sample = sorted[0].items[0];
      folded.push({
        objectKey,
        typeLabel: targetTypeLabel(sample.target_type),
        name: recordName(sample) || `#${sample.target_id}`,
        count: hiddenCount,
      });
    }
  }
  kept.sort((a, b) => b.anchorTime - a.anchorTime);

  const rows: RecentRow[] = kept.map((cluster) => {
    const itemsNewestFirst = cluster.items;
    const headline = itemsNewestFirst.find((item) => !EDIT_LIKE_ACTIONS.includes(item.action)) || itemsNewestFirst[0];
    const name = recordName(headline) || itemsNewestFirst.map(recordName).find(Boolean) || "";
    const typeLabel = targetTypeLabel(cluster.targetType);
    const verb = actionVerb(headline.action);
    const text = name ? `${verb}${typeLabel}「${name}」` : cluster.targetId > 0 ? `${verb}${typeLabel} #${cluster.targetId}` : `${verb}${typeLabel}`;
    const count = cluster.items.length;

    const actionOrder: string[] = [];
    const actionCounts: Record<string, number> = {};
    for (const item of itemsNewestFirst) {
      if (!actionOrder.includes(item.action)) actionOrder.push(item.action);
      actionCounts[item.action] = (actionCounts[item.action] || 0) + 1;
    }
    const sequenceText = actionOrder.map((action) => `${actionVerb(action)} ×${actionCounts[action]}`).join("、");

    const latestItem = itemsNewestFirst[0];
    const reasonText = recordReasonText(headline) || itemsNewestFirst.map(recordReasonText).find(Boolean) || "";
    const timeText = formatAgoText(latestItem.created_at);
    const route = actionRouteFor(cluster.targetType, cluster.targetId);
    const tooltip = [
      text,
      count > 1 ? `同对象 30 分钟时间窗内共 ${count} 次操作：${sequenceText}` : "",
      reasonText ? `说明：${reasonText}` : "",
      `最近一次：${formatDateTime(latestItem.created_at)}（${timeText}）`,
    ]
      .filter(Boolean)
      .join("\n");
    return {
      key: `${cluster.objectKey}:${latestItem?.id ?? 0}`,
      objectKey: cluster.objectKey,
      text,
      count,
      reasonText,
      timeText,
      sequenceText,
      dot: actionDotClass(headline.action),
      route,
      ariaLabel: `${text}${count > 1 ? `，合并 ${count} 次操作` : ""}，${timeText}`,
      tooltip,
    };
  });

  return { rows, folded };
});

const recentRows = computed(() => recentAggregation.value.rows);
const recentFolded = computed(() => recentAggregation.value.folded);
const visibleRecentRows = computed(() => recentRows.value.slice(0, RECENT_VISIBLE_ROWS));
const hiddenRecentRowCount = computed(() => Math.max(0, recentRows.value.length - RECENT_VISIBLE_ROWS));

/** 全部操作记录原始行（抽屉按时间倒序展示；与首页聚合不同，保留每条操作明细）。 */
const recentAllRows = computed<RecentAllRow[]>(() =>
  [...recentAllRecords.value]
    .sort((a, b) => {
      const diff = recordTime(b) - recordTime(a);
      return diff !== 0 ? diff : b.id - a.id;
    })
    .map((item) => {
      const typeLabel = targetTypeLabel(item.target_type);
      const verb = actionVerb(item.action);
      const name = recordName(item);
      const text = name
        ? `${verb}${typeLabel}「${name}」`
        : item.target_id > 0
          ? `${verb}${typeLabel} #${item.target_id}`
          : `${verb}${typeLabel}`;
      const reasonText = recordReasonText(item);
      const timeText = formatAgoText(item.created_at);
      const fullTime = formatDateTime(item.created_at);
      const route = actionRouteFor(item.target_type, item.target_id);
      return {
        key: `record-${item.id}`,
        id: item.id,
        text,
        reasonText,
        timeText,
        fullTime,
        dot: actionDotClass(item.action),
        route,
        ariaLabel: `${text}${reasonText ? `，${reasonText}` : ""}，${timeText}，打开对象`,
        tooltip: `${text}\n${reasonText ? `说明：${reasonText}\n` : ""}时间：${fullTime}`,
      };
    }),
);
const recentAllSummary = computed(() => {
  if (recentAllState.value === "loading") return "正在加载操作记录…";
  if (recentAllState.value === "error") return "操作记录加载失败";
  if (recentAllState.value !== "ok") return "";
  const count = recentAllRecords.value.length;
  if (recentAllHasMore.value) return `按时间倒序 · 已加载 ${count} 条，可继续加载更早记录（接口单次最多 200 条）`;
  return `按时间倒序 · 已显示全部 ${count} 条记录`;
});
const lastWorkPosition = computed<{ text: string; route: string; tooltip: string; aria: string; timeText: string; ctaLabel: string } | null>(() => {
  const sorted = [...recentRecords.value].sort((a, b) => {
    const d = recordTime(b) - recordTime(a);
    return d !== 0 ? d : b.id - a.id;
  });
  // 方案 71：仅取审核/编辑类动作（新建/删除/失效标记/恢复/归属调整不算），且目标路由必须能定位到对象或模块
  const item = sorted.find((row) => HANDLING_ACTIONS.has(row.action) && actionRouteFor(row.target_type, row.target_id) !== "/");
  if (!item) return null;
  const name = recordName(item);
  const typeLabel = targetTypeLabel(item.target_type);
  const verb = actionVerb(item.action);
  const text = name ? `${verb}${typeLabel}「${name}」` : item.target_id > 0 ? `${verb}${typeLabel} #${item.target_id}` : `${verb}${typeLabel}`;
  const route = actionRouteFor(item.target_type, item.target_id);
  return {
    text,
    route,
    tooltip: `${text} · ${formatDateTime(item.created_at)}（最近一次审核/编辑记录，非浏览历史；能定位对象时直接打开，否则打开对应模块列表；对象已删除/不存在时目标页会提示）`,
    aria: `继续最近处理：${text}`,
    timeText: formatAgoText(item.created_at),
    // 编辑类动作说「继续编辑」；审核/合并等已完成的处理说「继续处理」；不再用含糊的「查看」
    ctaLabel: EDIT_LIKE_ACTIONS.includes(item.action) ? "继续编辑" : "继续处理",
  };
});


async function loadRecentAll(reset = true) {
  if (!reset && (recentAllLoadingMore.value || !recentAllHasMore.value)) return;
  const seq = ++recentAllSeq;
  if (reset) {
    recentAllState.value = "loading";
    recentAllError.value = "";
    recentAllLoadingMore.value = false;
  } else {
    recentAllLoadingMore.value = true;
  }
  try {
    const offset = reset ? 0 : recentAllRecords.value.length;
    const items = await listReviewRecords(RECENT_DRAWER_PAGE_SIZE, { lite: true, offset }, { silent: true });
    if (seq !== recentAllSeq) return;
    const list = Array.isArray(items) ? items : [];
    if (reset) {
      recentAllRecords.value = list;
      recentAllHasMore.value = list.length >= RECENT_DRAWER_PAGE_SIZE;
    } else {
      const seen = new Set(recentAllRecords.value.map((item) => item.id));
      const fresh = list.filter((item) => !seen.has(item.id));
      recentAllRecords.value = [...recentAllRecords.value, ...fresh];
      // 旧后端忽略 offset 时返回重复首页 → fresh=0 → 停止「加载更早」；新后端按 offset 继续
      recentAllHasMore.value = list.length >= RECENT_DRAWER_PAGE_SIZE && fresh.length > 0;
    }
    recentAllState.value = "ok";
  } catch (error) {
    if (seq !== recentAllSeq) return;
    if (reset) {
      recentAllState.value = "error";
      recentAllError.value = describeError(error, "操作记录加载失败");
    } else {
      ElMessage.error(`加载更早记录失败：${describeError(error, "请稍后重试")}`);
    }
  } finally {
    if (seq === recentAllSeq) recentAllLoadingMore.value = false;
  }
}

function openRecentDrawer() {
  recentDrawerVisible.value = true;
  void loadRecentAll(true);
}

function loadMoreRecent() {
  void loadRecentAll(false);
}

// ---------------- ⑥ 运行中任务：status_norm 活跃/终态 + 转换通知 + 项目解析 ----------------
interface JobSnapshot {
  norm: string;
  stalled: boolean;
  progress: number;
}

let jobSnapshots = new Map<number, JobSnapshot>();
let jobSnapshotReady = false;

function jobNorm(job: Job): string {
  return String(job.status_norm || "").trim();
}

function jobIsStalled(job: Job): boolean {
  const norm = jobNorm(job);
  if (norm === "stalled") return true;
  return ACTIVE_JOB_NORMS.has(norm) && Boolean(job.is_stalled);
}

function jobNormLabel(job: Job): string {
  const norm = jobNorm(job);
  if (jobIsStalled(job)) return "待恢复";
  if (norm === "pending") return "排队中";
  if (norm === "retrying") return "重试中";
  if (norm === "running") return "执行中";
  return norm || "处理中";
}

function buildJobSnapshot(list: Job[]): Map<number, JobSnapshot> {
  return new Map(list.map((job) => [job.id, { norm: jobNorm(job), stalled: jobIsStalled(job), progress: job.progress ?? 0 }]));
}

function partialFailureCount(job: Job): number {
  const result = (job.result || {}) as Record<string, any>;
  const num = (value: unknown) => (typeof value === "number" && Number.isFinite(value) ? value : 0);
  const len = (value: unknown) => (Array.isArray(value) ? value.length : 0);
  const counts = [
    num(result.failed),
    num(result.failed_count),
    num(result.chunks_failed),
    num(result.errors_count),
    len(result.failed_chunks),
    len(result.failed_items),
    len(result.errors),
    len(result.llm_errors),
  ];
  const max = Math.max(0, ...counts);
  if (max > 0) return max;
  const llm = result.llm;
  if (llm && typeof llm === "object" && ["error", "unavailable"].includes(String((llm as Record<string, any>).status || ""))) return 1;
  return 0;
}

// 通知：单条跃迁逐条弹出；同一轮轮询同时结束/中断多个任务时合并为 1 条汇总通知
// （Element Plus 同步创建多条通知会因首条尚未挂载量不到高度而重叠遮挡，合并后既完整告知又不会叠在一起）。
type JobNotice = { title: string; message: string; type: "success" | "warning" | "error" | "info" };

function notifyJobNew(job: Job): JobNotice {
  return {
    title: "检测到新任务",
    message: `任务「${jobTypeLabel(job.type)}」#${job.id} ${jobNorm(job) === "pending" ? "已进入队列" : "已开始"}`,
    type: "info",
  };
}

function notifyJobStalled(job: Job): JobNotice {
  return {
    title: "任务可能已中断",
    message: `任务「${jobTypeLabel(job.type)}」#${job.id} 检测到中断（平台重启或进程异常退出），可在「运行中任务」重试`,
    type: "warning",
  };
}

function notifyJobTerminal(job: Job, norm: string): JobNotice {
  const base = `任务「${jobTypeLabel(job.type)}」#${job.id}`;
  if (norm === "partial_success") {
    const failedBlocks = partialFailureCount(job);
    return {
      title: "任务部分完成",
      message:
        failedBlocks > 0
          ? `${base} 部分完成（失败 ${failedBlocks} 块），请到对应页面查看结果`
          : `${base} 部分完成（部分内容失败），请到对应页面查看结果`,
      type: "warning",
    };
  }
  if (norm === "failed") {
    const reason = String(job.error || "").trim();
    return {
      title: "任务执行失败",
      message: `${base} 执行失败${reason ? `：${truncateText(reason, 60)}` : ""}，请到对应页面查看原因`,
      type: "error",
    };
  }
  if (norm === "cancelled") {
    return { title: "任务已取消", message: `${base} 已取消`, type: "info" };
  }
  if (norm === "completed") {
    return { title: "任务已完成", message: `${base} 已完成`, type: "success" };
  }
  return {
    title: "任务已结束",
    message: `${base} 已结束（状态：${norm || "未知"}），请到对应页面查看结果`,
    type: "info",
  };
}

function flushJobNotices(notices: JobNotice[]) {
  if (notices.length === 0) return;
  if (notices.length === 1) {
    ElNotification({ ...notices[0], offset: NOTIFICATION_OFFSET });
    return;
  }
  const hasError = notices.some((notice) => notice.type === "error");
  const hasWarning = notices.some((notice) => notice.type === "warning");
  ElNotification({
    title: `任务状态更新（${notices.length} 个）`,
    message: notices.map((notice) => notice.message).join("；"),
    type: hasError ? "error" : hasWarning ? "warning" : "info",
    duration: 8000,
    offset: NOTIFICATION_OFFSET,
  });
}

/** 任务跃迁检测：只比较 status_norm + is_stalled；首次加载只建快照不通知。 */
function detectJobTransitions(list: Job[]) {
  const next = buildJobSnapshot(list);
  if (!jobSnapshotReady) {
    jobSnapshots = next;
    jobSnapshotReady = true;
    return;
  }
  let refreshNeeded = false;
  const notices: JobNotice[] = [];
  for (const [id, snap] of next) {
    const prev = jobSnapshots.get(id);
    const job = list.find((item) => item.id === id);
    if (!job) continue;
    if (!prev) {
      if (ACTIVE_JOB_NORMS.has(snap.norm) && !snap.stalled) notices.push(notifyJobNew(job));
      continue;
    }
    const prevActiveLike = ACTIVE_JOB_NORMS.has(prev.norm) || prev.stalled || prev.norm === "stalled";
    const nowActive = ACTIVE_JOB_NORMS.has(snap.norm) && !snap.stalled;
    if (prevActiveLike && !nowActive) {
      if (snap.stalled) {
        if (!prev.stalled) notices.push(notifyJobStalled(job));
      } else if (!prev.stalled) {
        notices.push(notifyJobTerminal(job, snap.norm));
        refreshNeeded = true;
      } else {
        // 待恢复任务被重试/收尾：不重复弹失败通知，只刷新汇总
        refreshNeeded = true;
      }
    } else if (!prev.stalled && snap.stalled) {
      notices.push(notifyJobStalled(job));
    }
  }
  jobSnapshots = next;
  flushJobNotices(notices);
  if (refreshNeeded) scheduleRefresh();
}

function jobParamProjectId(job: Job): number | null {
  const raw = (job.params || {}).project_id;
  const id = Number(raw);
  return Number.isInteger(id) && id > 0 ? id : null;
}

function jobProjectIdFor(job: Job): number | null {
  const known = jobProjectIds.value[job.id];
  if (typeof known === "number") return known;
  return jobParamProjectId(job);
}

function jobProjectName(job: Job): string {
  const projectId = jobProjectIdFor(job);
  if (projectId === null) return "";
  return projectNameById.value[projectId] || `项目 #${projectId}`;
}

function jobProjectResolvingFor(job: Job): boolean {
  return Boolean(jobProjectResolving.value[job.id]);
}

function stalledRecoveryText(type: string): string {
  if (type === "requirement_analysis") return "可到「AI 需求分析」页尝试断点恢复，或直接重试";
  return "可到对应页面查看，或直接重试任务";
}

/**
 * 运行中任务的所属项目解析：优先 params.project_id；其次 requirement_id(s) / test_point_ids / document_id。
 * 仅对 running（非 stalled）任务按实体 ID 静默解析单次（stalled 只读 params.project_id，守住首载请求预算）。
 */
async function resolveJobProject(job: Job): Promise<void> {
  if (jobProjectIdFor(job) !== null || jobProjectResolving.value[job.id]) return;
  const params = (job.params || {}) as Record<string, any>;
  const silent = { silent: true };
  jobProjectResolving.value = { ...jobProjectResolving.value, [job.id]: true };
  let projectId: number | null = null;
  try {
    const requirementId = Number(params.requirement_id);
    const requirementIds = Array.isArray(params.requirement_ids) ? params.requirement_ids : [];
    const testPointIds = Array.isArray(params.test_point_ids) ? params.test_point_ids : [];
    if (Number.isInteger(requirementId) && requirementId > 0) {
      const detail = await getRequirement(requirementId, silent);
      projectId = detail?.requirement?.project_id ?? null;
    } else if (requirementIds.length > 0 && Number(requirementIds[0]) > 0) {
      const detail = await getRequirement(Number(requirementIds[0]), silent);
      projectId = detail?.requirement?.project_id ?? null;
    } else if (testPointIds.length > 0 && Number(testPointIds[0]) > 0) {
      const point = await getTestpoint(Number(testPointIds[0]), silent);
      projectId = point?.project_id ?? null;
    } else if (Number(params.document_id) > 0) {
      const doc = await getDocument(Number(params.document_id), silent);
      projectId = Number(doc?.project_id) || null;
    }
  } catch {
    projectId = null;
  }
  if (projectId !== null && projectId > 0) {
    jobProjectIds.value = { ...jobProjectIds.value, [job.id]: projectId };
  }
  jobProjectResolving.value = { ...jobProjectResolving.value, [job.id]: false };
}

function resolveActiveJobProjects() {
  for (const job of runningJobs.value) void resolveJobProject(job);
}

// ---------------- 数据加载 ----------------
async function fetchSummary(): Promise<void> {
  if (summaryRefreshing.value) return;
  summaryRefreshing.value = true;
  try {
    const data = await getDashboardSummary({ silent: true });
    summary.value = data;
    summaryState.value = "ok";
    summaryError.value = "";
    markUpdated();
  } catch (error) {
    summaryState.value = "error";
    summaryError.value = describeError(error, "汇总数据加载失败");
  } finally {
    summaryRefreshing.value = false;
  }
}

async function fetchJobs(): Promise<void> {
  try {
    const list = await listJobs(200, { silent: true });
    jobs.value = Array.isArray(list) ? list : [];
    jobsState.value = "ok";
    jobsError.value = "";
    jobsUpdatedAt.value = new Date();
    markUpdated();
    const active = jobs.value.filter((job) => ACTIVE_JOB_NORMS.has(jobNorm(job)) || jobNorm(job) === "stalled");
    runningJobs.value = active.filter((job) => !jobIsStalled(job));
    stalledJobs.value = active.filter((job) => jobIsStalled(job));
    detectJobTransitions(jobs.value);
    resolveActiveJobProjects();
  } catch (error) {
    jobsState.value = "error";
    jobsError.value = describeError(error, "任务状态加载失败");
  } finally {
    syncTimers();
  }
}

async function fetchAi(): Promise<void> {
  const [configResult, logsResult] = await Promise.allSettled([
    getAiConfig({ silent: true }),
    listCallLogs({ page: 1, size: 5 }, { silent: true }),
  ]);
  if (configResult.status === "fulfilled") {
    aiConfig.value = configResult.value || null;
    aiConfigState.value = "ok";
    aiConfigError.value = "";
  } else {
    aiConfigState.value = "error";
    aiConfigError.value = describeError(configResult.reason, "AI 配置读取失败");
  }
  if (logsResult.status === "fulfilled") {
    callLogs.value = logsResult.value?.items || [];
    callLogsState.value = "ok";
    callLogsError.value = "";
  } else {
    callLogsState.value = "error";
    callLogsError.value = describeError(logsResult.reason, "AI 调用记录加载失败");
  }
  if (configResult.status === "fulfilled" || logsResult.status === "fulfilled") markUpdated();
}

async function fetchRecent(): Promise<void> {
  try {
    // 方案 71：取 20 条（原 10 条）——最近处理只取审核/编辑类动作，样本太少时会被 create/delete/stale 挤出而误隐藏
    const items = await listReviewRecords(20, { lite: true }, { silent: true });
    recentRecords.value = Array.isArray(items) ? items : [];
    recentState.value = "ok";
    recentError.value = "";
    markUpdated();
  } catch (error) {
    recentState.value = "error";
    recentError.value = describeError(error, "最近操作加载失败");
  }
}

async function fetchFeeds(): Promise<void> {
  const tasks: Promise<void>[] = [];
  tasks.push(
    (async () => {
      try {
        const page = await listExecutions({ page: 1, size: FEED_FETCH_SIZE }, { silent: true });
        apiExecutions.value = page.items || [];
        apiExecTotal.value = page.total ?? apiExecutions.value.length;
        apiFeedState.value = "ok";
        apiFeedError.value = "";
      } catch (error) {
        apiFeedState.value = "error";
        apiFeedError.value = describeError(error, "接口执行动态加载失败");
      }
    })(),
  );
  tasks.push(
    (async () => {
      try {
        const page = await listE2eRuns({ page: 1, size: FEED_FETCH_SIZE }, { silent: true });
        e2eRuns.value = page.items || [];
        e2eRunTotal.value = page.total ?? e2eRuns.value.length;
        e2eFeedState.value = "ok";
        e2eFeedError.value = "";
      } catch (error) {
        e2eFeedState.value = "error";
        e2eFeedError.value = describeError(error, "Web 执行动态加载失败");
      }
    })(),
  );
  await Promise.all(tasks);
  if (apiFeedState.value === "ok" || e2eFeedState.value === "ok") {
    feedsUpdatedAt.value = new Date();
    markUpdated();
  }
  detectExecFinished();
  syncTimers();
}

// 执行结束检测：运行中的执行从 feed 中变为非运行中 → 触发防抖汇总刷新
let lastRunningExecKeys: string[] = [];
function currentRunningExecKeys(): string[] {
  const keys: string[] = [];
  if (apiFeedState.value === "ok") {
    for (const row of apiExecutions.value) {
      if (["running", "pending"].includes(row.status)) keys.push(`api:${row.id}`);
    }
  }
  if (e2eFeedState.value === "ok") {
    for (const run of e2eRuns.value) {
      if (["running", "queued", "preparing"].includes(run.status)) keys.push(`web:${run.id}`);
    }
  }
  return keys;
}

function detectExecFinished() {
  const next = currentRunningExecKeys();
  const finished = lastRunningExecKeys.filter((key) => !next.includes(key));
  if (lastRunningExecKeys.length > 0 && finished.length > 0) scheduleRefresh();
  lastRunningExecKeys = next;
}

// ---------------- 轮询 / 定时器 / 可见性 ----------------
let fastTimer: number | null = null;
let execTimer: number | null = null;
let slowTimer: number | null = null;
let refreshDebounce: number | null = null;

function syncTimers() {
  if (typeof document !== "undefined" && document.hidden) return;
  const hasRunningJobs = runningJobs.value.length > 0;
  if (hasRunningJobs && fastTimer === null) {
    fastTimer = window.setInterval(() => {
      if (document.hidden) return;
      void fetchJobs();
      void fetchFeeds();
      notifyErrors(false);
    }, FAST_POLL_MS);
  } else if (!hasRunningJobs && fastTimer !== null) {
    window.clearInterval(fastTimer);
    fastTimer = null;
  }
  const hasRunningExec =
    (apiFeedState.value === "ok" && apiExecutions.value.some((row) => ["running", "pending"].includes(row.status))) ||
    (e2eFeedState.value === "ok" && e2eRuns.value.some((run) => ["running", "queued", "preparing"].includes(run.status)));
  if (hasRunningExec && execTimer === null) {
    execTimer = window.setInterval(() => {
      if (document.hidden) return;
      void fetchFeeds();
      notifyErrors(false);
    }, EXEC_POLL_MS);
  } else if (!hasRunningExec && execTimer !== null) {
    window.clearInterval(execTimer);
    execTimer = null;
  }
}

function startSlowTimer() {
  if (slowTimer !== null) return;
  slowTimer = window.setInterval(() => {
    if (document.hidden) return;
    void (async () => {
      await Promise.all([fetchSummary(), fetchRecent(), fetchAi(), fetchJobs(), fetchFeeds()]);
      notifyErrors(false);
    })();
  }, SLOW_POLL_MS);
}

function stopAllTimers() {
  if (fastTimer !== null) {
    window.clearInterval(fastTimer);
    fastTimer = null;
  }
  if (execTimer !== null) {
    window.clearInterval(execTimer);
    execTimer = null;
  }
  if (slowTimer !== null) {
    window.clearInterval(slowTimer);
    slowTimer = null;
  }
  if (refreshDebounce !== null) {
    window.clearTimeout(refreshDebounce);
    refreshDebounce = null;
  }
}

/** 任务结束/取消/执行结束触发：防抖刷新 summary + 最近操作 + AI 调用日志 + feeds。 */
function scheduleRefresh() {
  if (refreshDebounce !== null) window.clearTimeout(refreshDebounce);
  refreshDebounce = window.setTimeout(() => {
    refreshDebounce = null;
    if (document.hidden) return;
    void (async () => {
      await Promise.all([fetchSummary(), fetchRecent(), fetchAi(), fetchFeeds()]);
      notifyErrors(false);
    })();
  }, REFRESH_DEBOUNCE_MS);
}

function onVisibilityChange() {
  if (document.hidden) {
    stopAllTimers();
    return;
  }
  void (async () => {
    await Promise.all([fetchSummary(), fetchJobs(), fetchAi(), fetchRecent(), fetchFeeds()]);
    notifyErrors(false);
    syncTimers();
    startSlowTimer();
  })();
}

async function loadInitial() {
  await Promise.all([fetchSummary(), fetchJobs(), fetchAi(), fetchRecent(), fetchFeeds()]);
  resolveActiveJobProjects();
  syncTimers();
  notifyErrors(false);
}

async function retryErrors() {
  if (retryingErrors.value) return;
  const keys = new Set(errorItems.value.map((item) => item.key));
  if (keys.size === 0) return;
  retryingErrors.value = true;
  try {
    const tasks: Promise<void>[] = [];
    if (["summary", "assets", "clarifications", "e2e", "executions", "projects"].some((key) => keys.has(key))) {
      tasks.push(fetchSummary());
    }
    if (keys.has("jobs")) tasks.push(fetchJobs());
    if (keys.has("ai") || keys.has("callLogs")) tasks.push(fetchAi());
    if (keys.has("recent")) tasks.push(fetchRecent());
    if (keys.has("apiFeed") || keys.has("e2eFeed")) tasks.push(fetchFeeds());
    await Promise.all(tasks);
    syncTimers();
    notifyErrors(true);
  } finally {
    retryingErrors.value = false;
  }
}

async function refreshJobsNow() {
  if (jobsRefreshing.value) return;
  jobsRefreshing.value = true;
  try {
    await fetchJobs();
    notifyErrors(false);
  } finally {
    jobsRefreshing.value = false;
  }
}

async function refreshExecNow() {
  if (execRefreshing.value) return;
  execRefreshing.value = true;
  try {
    await fetchFeeds();
    notifyErrors(false);
  } finally {
    execRefreshing.value = false;
  }
}

async function cancelRunningJob(job: Job) {
  try {
    await ElMessageBox.confirm(
      `确认取消任务 #${job.id}（${jobTypeLabel(job.type)}）？已完成的子任务结果会保留。`,
      "取消任务确认",
      { type: "warning", confirmButtonText: "取消任务", cancelButtonText: "再想想" },
    );
  } catch {
    return;
  }
  try {
    await cancelJob(job.id);
    ElMessage.info(`已请求取消任务 #${job.id}，将在当前步骤结束后生效`);
    await fetchJobs();
    notifyErrors(false);
    scheduleRefresh();
  } catch {
    /* 全局拦截器已提示 */
  }
}

async function retryStalledJob(job: Job) {
  if (retryingJobId.value !== null) return;
  retryingJobId.value = job.id;
  try {
    const res = await retryJob(job.id);
    ElMessage.success(`已创建重试任务 #${res.job_id}（${jobTypeLabel(job.type)}）`);
    await fetchJobs();
    notifyErrors(false);
  } catch {
    /* 全局拦截器已提示 */
  } finally {
    retryingJobId.value = null;
  }
}

// ---------------- Signal Desk 2.0：当前异常 / 待办队列 / 最近执行 / 信号条 ----------------
const terminalWebStatuses = ["passed", "failed", "error", "cancelled", "interrupted"];
function webRunTerminal(run: E2ERun): boolean {
  return terminalWebStatuses.includes(run.status);
}

interface AnomalyView {
  degraded: boolean;
  kind: "web" | "api";
  id: number;
  route: string;
  passed: number;
  failed: number;
  skipped: number;
  name: string;
  context: string;
  /** 方案 71 文案：明确对象（套件/项目/环境），让 NOW 标题说人话（不再「Web 执行 #2 有 1 个失败待定位」） */
  projectName: string;
  suiteName: string;
  environmentName: string;
  timeText: string;
  time: number;
  detail: string;
}

interface SignalBar {
  id: number;
  /** ok=通过；fail=当前未解决失败；hist=历史失败且已被后续通过覆盖；old=历史失败但未被后续通过覆盖；neutral=取消/中断 */
  cls: "ok" | "fail" | "hist" | "old" | "neutral";
  current: boolean;
  covered: boolean;
  title: string;
  aria: string;
  route: string;
}

interface GovRow {
  key: string;
  label: string;
  open: number;
  reqText: string;
  actionable: number;
  actionReqText: string;
  actionLabel: string;
  actionRoute: string;
  actionAria: string;
  tone: WorkTone;
  titleAttr: string;
}

interface QueueRow {
  key: string;
  kind: "exec" | "review" | "gov" | "recover" | "next";
  title: string;
  countText: string;
  meta: string;
  tone: WorkTone;
  icon: Component;
  actionLabel: string;
  actionAria: string;
  actionRoute: string;
  wideOnly: boolean;
  titleAttr: string;
  countTone: "danger" | "normal";
  isGov: boolean;
}

interface RecentExecRow {
  key: string;
  kind: "web" | "api";
  kindLabel: string;
  id: number;
  statusText: string;
  statusClass: "ok" | "fail" | "warn" | "normal" | "running" | "neutral";
  historical: boolean;
  current: boolean;
  /** 仅历史失败有意义：是否被同组后续通过覆盖（false=历史失败未覆盖） */
  covered: boolean;
  metrics: string;
  timeText: string;
  route: string;
  titleAttr: string;
  startedAt: number;
  wideOnly: boolean;
}

interface LatestFailedPill {
  id: number;
  kind: "web" | "api";
  route: string;
  current: boolean;
  unknown: boolean;
  covered: boolean;
}

function webAnomalyBriefToView(run: DashboardAnomalyWebRun): AnomalyView {
  return {
    degraded: false,
    kind: "web",
    id: run.id,
    route: `/e2e/runs?id=${run.id}`,
    passed: run.passed_count || 0,
    failed: (run.failed_count || 0) + (run.error_count || 0),
    skipped: (run.blocked_count || 0) + (run.skipped_count || 0),
    name: "Web 执行",
    context: [run.project_name, run.suite_name].filter((v, i, arr) => !!v && arr.indexOf(v) === i).join(" · "),
    projectName: run.project_name || "",
    suiteName: run.suite_name || "",
    environmentName: "",
    timeText: formatAgoText(run.started_at),
    time: parseBackendTime(run.started_at),
    detail: run.error_summary || "",
  };
}

function apiAnomalyBriefToView(row: DashboardAnomalyApiExecution): AnomalyView {
  return {
    degraded: false,
    kind: "api",
    id: row.id,
    route: `/executions?id=${row.id}`,
    passed: row.passed || 0,
    failed: row.failed || 0,
    skipped: (row.skipped_stale || 0) + (row.skipped_conflict || 0),
    name: "接口执行",
    context: [row.project_name, row.environment_name].filter((v, i, arr) => !!v && arr.indexOf(v) === i).join(" · "),
    projectName: row.project_name || "",
    suiteName: "",
    environmentName: row.environment_name || "",
    timeText: formatAgoText(row.started_at),
    time: parseBackendTime(row.started_at),
    detail: row.error_summary || "",
  };
}

/**
 * 方案 71：当前未解决 / 已覆盖 / 历史未覆盖 统一由服务端全量判定驱动（不受 feed 50 条限制）；
 * 旧后端无 anomalies 字段时回退到 feed 推导（保留原行为，便于灰度/回滚）。
 */
const currentWebIds = computed<Set<number>>(() => {
  const a = execAnomalies.value;
  if (a) return new Set(a.web.unresolved.map((run) => run.id));
  return new Set(unresolvedWebRuns.value.map((run) => run.id));
});
const currentApiIds = computed<Set<number>>(() => {
  const a = execAnomalies.value;
  if (a) return new Set(a.api.unresolved.map((row) => row.id));
  return new Set(unresolvedApiExecutions.value.map((row) => row.id));
});
const coveredWebIds = computed<Set<number> | null>(() => {
  const a = execAnomalies.value;
  return a ? new Set(a.web.covered_failed_ids) : null;
});
const coveredApiIds = computed<Set<number> | null>(() => {
  const a = execAnomalies.value;
  return a ? new Set(a.api.covered_failed_ids) : null;
});
const unresolvedWebCount = computed(() => (execAnomalies.value ? execAnomalies.value.web.unresolved.length : unresolvedWebRuns.value.length));
const unresolvedApiCount = computed(() => (execAnomalies.value ? execAnomalies.value.api.unresolved.length : unresolvedApiExecutions.value.length));

/** 每个套件/项目最近一次终态执行（旧后端回退用；服务端 anomalies 可用时仅用于兜底）。 */
const latestWebBySuite = computed<Map<string, E2ERun>>(() => {
  const map = new Map<string, E2ERun>();
  for (const run of e2eRuns.value) {
    if (!webRunTerminal(run)) continue;
    const key = run.suite_id != null ? `suite:${run.suite_id}` : `run:${run.id}`;
    const prev = map.get(key);
    const t = parseBackendTime(run.started_at);
    const pt = prev ? parseBackendTime(prev.started_at) : 0;
    if (!prev || t > pt || (t === pt && run.id > prev.id)) map.set(key, run);
  }
  return map;
});

const unresolvedWebRuns = computed<E2ERun[]>(() => {
  if (e2eFeedState.value !== "ok") return [];
  return [...latestWebBySuite.value.values()].filter((run) => run.status === "failed" || run.status === "error");
});

const latestApiByProject = computed<Map<string, ExecutionSummary>>(() => {
  const map = new Map<string, ExecutionSummary>();
  for (const row of apiExecutions.value) {
    if (!["completed", "failed", "cancelled"].includes(row.status)) continue;
    const key = row.project_id != null ? `project:${row.project_id}` : row.environment_id != null ? `env:${row.environment_id}` : `exec:${row.id}`;
    const prev = map.get(key);
    const t = parseBackendTime(row.started_at);
    const pt = prev ? parseBackendTime(prev.started_at) : 0;
    if (!prev || t > pt || (t === pt && row.id > prev.id)) map.set(key, row);
  }
  return map;
});

const unresolvedApiExecutions = computed<ExecutionSummary[]>(() => {
  if (apiFeedState.value !== "ok") return [];
  return [...latestApiByProject.value.values()].filter((row) => row.status === "failed");
});

const unresolvedAnomalies = computed<AnomalyView[]>(() => {
  // 方案 71：服务端全量判定（套件/单场景/接口项目分组；新→旧），不再受 50 条 feed 限制
  const anomalies = execAnomalies.value;
  if (anomalies) {
    const rows = [
      ...anomalies.web.unresolved.map((run) => webAnomalyBriefToView(run)),
      ...anomalies.api.unresolved.map((row) => apiAnomalyBriefToView(row)),
    ];
    rows.sort((a, b) => b.time - a.time || b.id - a.id);
    return rows;
  }
  // 回退：旧后端无 anomalies 时按 feed 推导（Web 按套件、接口按项目）
  const rows: AnomalyView[] = [];
  for (const run of unresolvedWebRuns.value) rows.push(webAnomalyBriefToView(run as unknown as DashboardAnomalyWebRun));
  for (const row of unresolvedApiExecutions.value) rows.push(apiAnomalyBriefToView(row as unknown as DashboardAnomalyApiExecution));
  rows.sort((a, b) => b.time - a.time || b.id - a.id);
  return rows;
});

/** 当前未解决异常；仅当「全量异常判定不可用且执行动态加载失败」时降级为「待确认」，避免误报已清空。 */
const anomalyView = computed<AnomalyView | null>(() => {
  if (unresolvedAnomalies.value.length > 0) return unresolvedAnomalies.value[0];
  const anomaliesKnown = execAnomalies.value !== null;
  if (!anomaliesKnown && (e2eFeedState.value === "error" || apiFeedState.value === "error") && execRunLevel.value.failed > 0) {
    const target = latestFailedTarget.value;
    return {
      degraded: true,
      kind: target?.kind || "web",
      id: target?.id || 0,
      route: target?.route || "/e2e/runs?project_id=0",
      passed: execRunLevel.value.passed,
      failed: execRunLevel.value.failed,
      skipped: 0,
      name: target ? (target.kind === "web" ? "Web 执行" : "接口执行") : "执行",
      context: "",
      projectName: "",
      suiteName: "",
      environmentName: "",
      timeText: target ? formatAgoText(latestFailedWebRun.value?.started_at || latestFailedApiExecution.value?.started_at || null) : "",
      time: target?.time || 0,
      detail: target?.detail || "",
    };
  }
  return null;
});

/**
 * 方案 71 文案：NOW 主标题必须让人一眼看懂「谁、出了什么事、要做什么」。
 * 旧文案「Web 执行 #2 有 1 个失败待定位」的问题：① #2 是执行记录编号；② "失败待定位" 是内部术语；
 * ③ "1 个失败" 没说是场景还是步骤。新结构：对象（套件/项目）+ 事实（N 个场景/用例未通过）+ 动作（需要定位原因）。
 */
const nowAnomalySubject = computed(() => {
  const a = anomalyView.value;
  if (!a) return "";
  if (a.kind === "web") {
    if (a.suiteName) return `「${a.suiteName}」`;
    if (a.projectName) return `「${a.projectName}」的 Web 自动化`;
    return `Web 自动化执行 #${a.id}`;
  }
  if (a.projectName) return `「${a.projectName}」`;
  if (a.environmentName) return `「${a.environmentName}」`;
  return `接口执行 #${a.id}`;
});
const nowAnomalyHeadline = computed(() => {
  const a = anomalyView.value;
  if (!a) return "";
  if (a.degraded) return `近 ${windowDays.value} 天有 ${a.failed} 次执行失败待确认`;
  // 标题只陈述「谁 + 出了什么事」；「需要定位原因」放下方影响说明，避免 1440 下标题折行断词
  if (a.kind === "web") return `${nowAnomalySubject.value}有 ${a.failed} 个场景未通过`;
  if (a.failed > 0) return `${nowAnomalySubject.value}有 ${a.failed} 个接口用例未通过`;
  return `${nowAnomalySubject.value}接口执行异常`;
});
const nowAnomalySubline = computed(() => {
  const a = anomalyView.value;
  if (!a || a.degraded) return "";
  const parts: string[] = [];
  if (a.kind === "web") {
    parts.push(`Web 自动化执行记录 #${a.id}`);
    parts.push(`通过 ${a.passed} · 失败 ${a.failed}`);
    // 标题已用套件名时，副行补项目；标题只剩项目时无需重复
    if (a.projectName && a.suiteName) parts.push(`项目：${a.projectName}`);
  } else {
    parts.push(`接口执行记录 #${a.id}`);
    parts.push(a.failed > 0 ? `通过 ${a.passed} · 失败 ${a.failed}` : "未产生用例结果");
    if (a.environmentName && a.projectName) parts.push(`环境：${a.environmentName}`);
  }
  parts.push(a.timeText);
  if (a.detail) parts.push(a.detail);
  return parts.join(" / ");
});

const nowAnomaly = anomalyView;

const signalBars = computed<SignalBar[]>(() => {
  if (e2eFeedState.value !== "ok") return [];
  const currentIds = currentWebIds.value;
  const coveredIds = coveredWebIds.value;
  const web = e2eRuns.value
    .filter(webRunTerminal)
    .sort((a, b) => parseBackendTime(a.started_at) - parseBackendTime(b.started_at) || a.id - b.id)
    .slice(-8);
  return web.map((run) => {
    const current = currentIds.has(run.id);
    const failed = run.status === "failed" || run.status === "error";
    // 已覆盖仅当同组后续确有通过；旧后端无全量判定时回退按历史已覆盖展示
    const covered = failed && !current && (coveredIds ? coveredIds.has(run.id) : true);
    const cls: SignalBar["cls"] = run.status === "passed" ? "ok" : failed ? (current ? "fail" : covered ? "hist" : "old") : "neutral";
    const label =
      run.status === "passed"
        ? "全部通过"
        : run.status === "failed"
          ? "执行失败"
          : run.status === "error"
            ? "执行异常"
            : run.status === "cancelled"
              ? "已取消"
              : "已中断";
    const skipped = (run.blocked_count || 0) + (run.skipped_count || 0);
    const failedTotal = (run.failed_count || 0) + (run.error_count || 0);
    const suffix = current ? "（待处理：之后还没有通过）" : failed ? (covered ? "（后来已通过：同组之后跑通了）" : "（后来没通过：之后没有再通过）") : "";
    return {
      id: run.id,
      cls,
      current,
      covered,
      route: `/e2e/runs?id=${run.id}`,
      title: `Web 执行 #${run.id} · ${label}${suffix} · 通过 ${run.passed_count || 0} / 失败 ${failedTotal}${skipped ? ` / 跳过 ${skipped}` : ""} · 点击打开报告`,
      aria: `Web 执行 #${run.id} ${label}${current ? "，待处理" : failed ? (covered ? "，后来已通过" : "，后来没通过") : ""}`,
    };
  });
});

const signalSummary = computed(() => {
  const s = { current: 0, hist: 0, old: 0, passed: 0, neutral: 0 };
  for (const bar of signalBars.value) {
    if (bar.cls === "ok") s.passed += 1;
    else if (bar.cls === "fail") s.current += 1;
    else if (bar.cls === "hist") s.hist += 1;
    else if (bar.cls === "old") s.old += 1;
    else s.neutral += 1;
  }
  return s;
});

const signalLegend = computed(() => {
  const s = signalSummary.value;
  const parts: string[] = [];
  if (s.current) parts.push(`${s.current} 次待处理失败`);
  if (s.hist) parts.push(`${s.hist} 次失败（后来已通过）`);
  if (s.old) parts.push(`${s.old} 次失败（后来没通过）`);
  if (s.neutral) parts.push(`${s.neutral} 次取消/中断`);
  if (s.passed) parts.push(`${s.passed} 次通过`);
  return parts.join(" · ");
});
/** 当前未解决异常中，不在「最近 8 次」信号条内的数量（全量判定 vs 近 8 次窗口的差异）。 */
const unresolvedOutsideBars = computed(() => {
  const ids = new Set(signalBars.value.map((bar) => bar.id));
  return unresolvedAnomalies.value.filter((a) => !(a.kind === "web" && ids.has(a.id))).length;
});
/**
 * 信号条底部说明（方案 71 文案 2）：
 * 当前未解决异常按全量判定，可能早于「最近 8 次」（如生产 #2 为 7 天前失败，不在近 8 次内）。
 * 此时明确写出「当前未解决 Web #2 不在近 8 次内」，避免与图例「历史失败（已覆盖）」被读成矛盾。
 */
const signalNote = computed(() => {
  if (signalBars.value.length === 0) return "";
  const outside = unresolvedOutsideBars.value;
  if (outside <= 0) return "真实执行 · 点击看报告";
  const total = unresolvedAnomalies.value.length;
  if (total === 1 && outside === 1) {
    const a = unresolvedAnomalies.value[0];
    return `当前失败 ${a.kind === "web" ? "Web" : "接口"} #${a.id} 不在最近 8 次里`;
  }
  if (outside === total) return `当前 ${total} 项失败都不在最近 8 次里`;
  return `另有 ${outside} 项待处理失败不在最近 8 次里`;
});
const signalNoteTitle = computed(() => {
  const outside = unresolvedOutsideBars.value;
  const base = "最近 8 次只展示最近 8 次 Web 执行；待处理失败按套件/项目看全部历史（不限 30 天），可能更早。「后来已通过」只说明之后同一组跑通了，不代表问题已修好。";
  return outside > 0 ? `${base} 当前有 ${unresolvedAnomalies.value.length} 项失败待处理，其中 ${outside} 项不在最近 8 次里（见上方 NOW / 待办 / 最近执行）。` : base;
});
const signalLegendTitle = "「后来已通过」= 失败之后，同一套件/项目又跑通了；只说明后来通过，不代表问题已修好。";
/** NOW 徽标口径（hover 可读）：计算规则与时间范围。 */
const nowBadgeTitle = computed(() => {
  const a = anomalyView.value;
  if (!a) return "";
  if (a.degraded) return "执行明细加载失败，无法判断是否待处理；请重试执行动态。";
  return `待处理失败 = 同一套件（无套件看单场景；接口看同一项目）最近一次执行失败/异常，而且之后还没有通过；看全部历史，不限 30 天，也不限于最近 8 次。当前共 ${unresolvedAnomalies.value.length} 项，NOW 展示最新一项。「后来已通过」只说明之后同一组跑通了，不代表问题已修好。`;
});

const governanceRows = computed<GovRow[]>(() => {
  if (!clarOk.value) return [];
  const clar = summary.value?.clarifications;
  if (!clar) return [];
  const rows: GovRow[] = [];
  for (const spec of GOV_KINDS) {
    const isGeneral = spec.kind === "general";
    const open = isGeneral ? clar.general_open ?? 0 : clar.by_kind?.[spec.kind] ?? 0;
    if (open <= 0) continue;
    const reqRaw = isGeneral ? clar.general_requirements : clar.by_kind_requirements?.[spec.kind];
    const actionReqRaw = isGeneral ? clar.general_requirements_actionable : clar.by_kind_requirements_actionable?.[spec.kind];
    const scope = (isGeneral ? clar.general_by_scope : clar.by_kind_scope?.[spec.kind]) || { on_needs_review: 0, on_draft: 0, on_approved: 0, on_stale: 0 };
    const actionable = scope.on_needs_review ?? 0;
    const allRoute = `/requirements?review_status=all&clarification_kind=${spec.kind}&project_id=0`;
    const actionableRoute = `/requirements?review_status=needs_review&stale=0&clarification_kind=${spec.kind}&project_id=0`;
    const { actionLabel, actionAria } = govActionPresentation(spec.kind, spec.label, actionable, actionReqRaw, reqRaw);
    rows.push({
      key: `gov-${spec.kind}`,
      label: spec.label,
      open,
      reqText: typeof reqRaw === "number" ? String(reqRaw) : "—",
      actionable,
      actionReqText: typeof actionReqRaw === "number" ? String(actionReqRaw) : "—",
      actionLabel,
      actionRoute: actionable > 0 ? actionableRoute : allRoute,
      actionAria,
      tone: actionable > 0 ? "warn" : "neutral",
      titleAttr: `${spec.label}：开放质疑点 ${open} 条（不是待办任务数）；涉及 ${typeof reqRaw === "number" ? reqRaw : "—"} 条需求；当前可处理 ${actionable} 条${typeof actionReqRaw === "number" ? `（对应 ${actionReqRaw} 条需求）` : ""}；${spec.impact}`,
    });
  }
  return rows;
});

const governanceTotals = computed(() => ({
  open: governanceRows.value.reduce((sum, row) => sum + row.open, 0),
  actionable: governanceRows.value.reduce((sum, row) => sum + row.actionable, 0),
}));

const showGovDetail = ref(false);
const showAllQueue = ref(false);
const queueFilter = ref<"all" | "exec" | "review" | "gov" | "recover" | "next">("all");
const jobsDrawerVisible = ref(false);

const queueRows = computed<QueueRow[]>(() => {
  const rows: QueueRow[] = [];
  let govAdded = false;
  for (const item of allWorkItems.value) {
    if (item.key === "exec-failed") {
      const anomaly = anomalyView.value;
      const count = anomaly ? (anomaly.degraded ? anomaly.failed : unresolvedAnomalies.value.length) : item.count;
      const targetRoute = anomaly?.id ? anomaly.route : item.actionRoute;
      rows.push({
        key: "exec-failed",
        kind: "exec",
        title: "执行失败",
        countText: anomaly?.degraded ? `近 ${windowDays.value} 天 ${count} 次` : `待处理 ${count} 项`,
        meta: anomaly?.degraded
          ? "执行明细加载失败，无法判断是否待处理"
          : `${anomaly?.kind === "api" ? "接口执行记录" : "Web 执行记录"} #${anomaly?.id ?? "—"}${anomaly?.context ? `「${anomaly.context}」` : ""}${anomaly?.kind === "api" ? (unresolvedWebCount.value ? ` · Web ${unresolvedWebCount.value} 项` : "") : unresolvedApiCount.value ? ` · 接口 ${unresolvedApiCount.value} 项` : ""} · 只算待处理失败`,
        tone: "danger",
        icon: markRaw(Warning),
        actionLabel: anomaly?.degraded ? `查看${anomaly?.kind === "api" ? "接口执行记录" : "Web 执行记录"}` : anomaly?.kind === "api" ? "查看详情" : "查看报告",
        actionAria: anomaly?.degraded ? `查看${anomaly?.kind === "api" ? "接口执行记录" : " Web 执行记录"}` : `查看失败${anomaly?.kind === "api" ? "接口执行" : " Web 执行"} #${anomaly?.id} 的${anomaly?.kind === "api" ? "详情" : "报告"}`,
        actionRoute: targetRoute,
        wideOnly: false,
        titleAttr: item.titleAttr,
        countTone: "danger",
        isGov: false,
      });
      continue;
    }
    if (item.key.startsWith("gov-")) {
      if (govAdded) continue;
      govAdded = true;
      rows.push({
        key: "gov-merged",
        kind: "gov",
        title: "开放质疑点",
        countText: `${governanceRows.value.length} 类`,
        meta: `总量 ${governanceTotals.value.open.toLocaleString("en-US")} 条（≠ 待办数）· 当前可处理 ${governanceTotals.value.actionable} 条`,
        tone: governanceTotals.value.actionable > 0 ? "warn" : "neutral",
        icon: markRaw(Tickets),
        actionLabel: "",
        actionAria: "",
        actionRoute: "",
        wideOnly: false,
        titleAttr: `开放质疑点 ${governanceRows.value.length} 类：总量 ${governanceTotals.value.open} 条（不是待办任务数）；当前可处理 ${governanceTotals.value.actionable} 条；展开查看每类的 开放质疑点 / 涉及需求 / 当前可处理`,
        countTone: "normal",
        isGov: true,
      });
      continue;
    }
    const kind: QueueRow["kind"] = item.key.startsWith("asset-") ? "recover" : item.key.startsWith("next-") ? "next" : "review";
    rows.push({
      key: item.key,
      kind,
      title: item.title,
      countText: item.countText,
      meta: item.impact,
      tone: item.tone,
      icon: item.icon,
      actionLabel: item.actionLabel,
      actionAria: item.actionAria,
      actionRoute: item.actionRoute,
      wideOnly: kind === "recover",
      titleAttr: item.titleAttr,
      countTone: item.tone === "danger" ? "danger" : "normal",
      isGov: false,
    });
  }
  return rows;
});

const queueCounts = computed(() => {
  const counts = { all: allWorkItems.value.length, exec: 0, review: 0, gov: 0, recover: 0, next: 0 };
  for (const item of allWorkItems.value) {
    if (item.key === "exec-failed") counts.exec += 1;
    else if (item.key.startsWith("gov-")) counts.gov += 1;
    else if (item.key.startsWith("asset-")) counts.recover += 1;
    else if (item.key.startsWith("next-")) counts.next += 1;
    else counts.review += 1;
  }
  return counts;
});

const queueTabs = computed(() => {
  const c = queueCounts.value;
  const tabs: { key: typeof queueFilter.value; label: string; count: number }[] = [
    { key: "all", label: "全部", count: c.all },
    { key: "exec", label: "执行", count: c.exec },
    { key: "review", label: "复核/审核", count: c.review },
    { key: "gov", label: "质疑点", count: c.gov },
    { key: "recover", label: "恢复/回溯", count: c.recover },
  ];
  if (c.next > 0) tabs.push({ key: "next", label: "引导", count: c.next });
  return tabs;
});

const queueRowsFiltered = computed(() => {
  if (queueFilter.value === "all") return queueRows.value;
  return queueRows.value.filter((row) => row.kind === queueFilter.value);
});

const queueHiddenText = computed(() => {
  const rest = allWorkItems.value.filter((item) => item.key.startsWith("asset-")).map((item) => `${item.title} ${item.countText}`);
  return rest.length ? rest.join(" · ") : "无";
});

const nowKind = computed<"loading" | "error" | "anomaly" | "work" | "clear">(() => {
  if (summaryState.value === "loading" || e2eFeedState.value === "loading" || apiFeedState.value === "loading") return "loading";
  if (summaryState.value === "error") return "error";
  if (anomalyView.value) return "anomaly";
  if (allWorkItems.value.length > 0) return "work";
  if (workState.value === "error") return "error";
  return "clear";
});

const nowWork = computed<WorkItem | null>(() => (nowKind.value === "work" ? allWorkItems.value[0] || null : null));

const fullDashboard = ref(false);
const offerQuickStart = computed(() => nowWork.value?.key==="next-upload-doc" && workTotal.value===1 &&
  coreStates.value.every(state=>state==="ok") && !errorItems.value.length &&
  !runningJobs.value.length && !stalledJobs.value.length && !recentRecords.value.length &&
  !apiExecutions.value.length && !e2eRuns.value.length && canStartReview(summary.value));
const showQuickStart = computed(()=>offerQuickStart.value && !fullDashboard.value);
async function setFullDashboard(value:boolean) {
  fullDashboard.value=value;
  await nextTick();
  document.querySelector<HTMLElement>(value?".dashboard .focus .btn-primary":".dashboard .start-primary")?.focus();
}

const nowExtra = computed(() => {
  if (nowKind.value === "anomaly") {
    const anomaly = anomalyView.value;
    if (!anomaly) return "";
    return anomaly.degraded ? "执行明细加载失败，无法判断是否待处理" : `共 ${unresolvedAnomalies.value.length} 项失败待处理`;
  }
  if (nowKind.value === "work") {
    const rest = allWorkItems.value.slice(1, 3).map((item) => `${item.title} ${item.countText}`);
    return rest.length ? `另：${rest.join(" · ")}` : "";
  }
  return "";
});

const nowHistoryText = computed(() => {
  if (nowKind.value === "anomaly") {
    const anomaly = anomalyView.value;
    return anomaly?.degraded ? "执行明细加载失败，暂无法判断是否已经后来通过；请重试执行动态。" : "先看失败报告找原因；处理前，这次回归不算通过。";
  }
  if (nowKind.value === "clear") {
    const hist = latestFailedTarget.value;
    if (hist && execRunLevel.value.failed > 0) {
      if (hist.covered) return `近 ${windowDays.value} 天失败 ${execRunLevel.value.failed} 次，后来都已通过；可继续查看历史记录。`;
      return `近 ${windowDays.value} 天失败 ${execRunLevel.value.failed} 次；最近失败 #${hist.id} 之后还没有通过（不算待处理，仅作历史记录），可继续查看历史记录。`;
    }
    return "当前没有待处理的失败或待办事项。";
  }
  if (nowKind.value === "work") {
    const hist = latestFailedTarget.value;
    if (hist) {
      return hist.covered
        ? `最近失败 #${hist.id} 后来已通过，作为历史记录保留，不占待办。`
        : `最近失败 #${hist.id} 之后还没有通过（仅作历史记录，不占待办）。`;
    }
    return "当前没有待处理的失败。";
  }
  return "";
});

const recentExecRows = computed<RecentExecRow[]>(() => {
  // 方案 71：当前/已覆盖由服务端全量判定驱动；旧后端回退 feed（历史失败按已覆盖展示）
  const webCurrentIds = currentWebIds.value;
  const apiCurrentIds = currentApiIds.value;
  const webCovered = coveredWebIds.value;
  const apiCovered = coveredApiIds.value;
  const rows: RecentExecRow[] = [];
  for (const run of e2eRuns.value) {
    const current = webCurrentIds.has(run.id);
    const failed = run.status === "failed" || run.status === "error";
    const historical = failed && !current;
    const covered = historical && (webCovered ? webCovered.has(run.id) : true);
    // E2E 真实进行中状态为 queued/preparing/running；此前未映射 queued/preparing，会直接显示英文原文
    const running = E2E_RUN_IN_PROGRESS.includes(run.status);
    const failedTotal = (run.failed_count || 0) + (run.error_count || 0);
    const skipped = (run.blocked_count || 0) + (run.skipped_count || 0);
    const statusText = E2E_RUN_STATUS_LABELS[run.status] || run.status || "未知状态";
    const metrics = running
      ? run.status === "running"
        ? `已完成 ${run.completed ?? (run.passed_count || 0) + (run.failed_count || 0) + (run.error_count || 0)}/${run.total_count || "—"}`
        : `共 ${run.total_count || "—"} 个场景，尚未开始`
      : `通过 ${run.passed_count || 0} · 失败 ${failedTotal}${skipped ? ` · 跳过 ${skipped}` : ""}`;
    const historyNote = current
      ? "（待处理）"
      : historical
        ? covered
          ? "（后来已通过：同组之后跑通了）"
          : "（后来没通过：之后没有再通过）"
        : "";
    rows.push({
      key: `web-${run.id}`,
      kind: "web",
      kindLabel: "Web 执行",
      id: run.id,
      statusText,
      statusClass: run.status === "passed" ? "ok" : failed ? "fail" : running ? "running" : "neutral",
      historical,
      current,
      covered,
      metrics,
      timeText: formatAgoText(run.started_at),
      route: `/e2e/runs?id=${run.id}`,
      titleAttr: `Web 执行 #${run.id}${run.suite_name ? `「${run.suite_name}」` : ""}${run.project_name ? ` · 项目：${run.project_name}` : ""}\n状态：${statusText}${historyNote}\n${metrics}${run.error_summary ? `\n错误摘要：${run.error_summary}` : ""}\n开始时间：${run.started_at ? formatDateTime(run.started_at) : "—"}`,
      startedAt: parseBackendTime(run.started_at),
      wideOnly: false,
    });
  }
  for (const row of apiExecutions.value) {
    const current = apiCurrentIds.has(row.id);
    const infraFailed = row.status === "failed" && (row.failed || 0) === 0;
    const completedWithFail = row.status === "completed" && (row.failed || 0) > 0;
    const historical = row.status === "failed" && !current;
    const covered = historical && (apiCovered ? apiCovered.has(row.id) : true);
    const running = row.status === "running" || row.status === "pending";
    const skipped = (row.skipped_stale || 0) + (row.skipped_conflict || 0);
    const statusText =
      row.status === "completed"
        ? completedWithFail
          ? "用例有失败"
          : "全部通过"
        : row.status === "failed"
          ? infraFailed
            ? "执行异常"
            : "执行失败"
          : row.status === "running"
            ? "执行中"
            : row.status === "pending"
              ? "等待中"
              : row.status === "cancelled"
                ? "已取消"
                : row.status || "未知状态";
    const statusClass: RecentExecRow["statusClass"] =
      row.status === "completed" ? (completedWithFail ? "warn" : "ok") : row.status === "failed" ? "fail" : running ? "running" : "neutral";
    const metrics = infraFailed
      ? `未产生用例结果${skipped ? ` · 跳过 ${skipped}` : ""}`
      : running
        ? row.status === "running"
          ? "正在执行"
          : "等待开始"
        : `通过 ${row.passed || 0} · 失败 ${row.failed || 0}${skipped ? ` · 跳过 ${skipped}` : ""}`;
    const historyNote = current
      ? "（待处理）"
      : historical
        ? covered
          ? "（后来已通过：同项目之后跑通了）"
          : "（后来没通过：之后没有再通过）"
        : "";
    rows.push({
      key: `api-${row.id}`,
      kind: "api",
      kindLabel: "接口执行",
      id: row.id,
      statusText,
      statusClass,
      historical,
      current,
      covered,
      metrics,
      timeText: formatAgoText(row.started_at),
      route: `/executions?id=${row.id}`,
      titleAttr: `接口执行 #${row.id}${row.name ? `「${row.name}」` : ""}${row.project_name ? ` · 项目：${row.project_name}` : ""}\n状态：${statusText}${historyNote}\n${metrics}${row.error_summary ? `\n错误摘要：${row.error_summary}` : ""}\n开始时间：${row.started_at ? formatDateTime(row.started_at) : "—"}`,
      startedAt: parseBackendTime(row.started_at),
      wideOnly: false,
    });
  }
  // 方案 71：当前未解决异常若不在最近 50 条 feed 中（如老套件长期未通过），仍必须置顶出现在「最近执行」；
  // 否则 NOW 显示 #2 当前、最近执行列表却看不到它，二者不一致。用服务端全量异常 brief 补齐。
  const anomalies = execAnomalies.value;
  if (anomalies) {
    const seenWeb = new Set(e2eRuns.value.map((run) => run.id));
    const seenApi = new Set(apiExecutions.value.map((row) => row.id));
    for (const run of anomalies.web.unresolved) {
      if (seenWeb.has(run.id)) continue;
      const failedTotal = (run.failed_count || 0) + (run.error_count || 0);
      const skipped = (run.blocked_count || 0) + (run.skipped_count || 0);
      const statusText = run.status === "error" ? "执行异常" : "执行失败";
      const metrics = `通过 ${run.passed_count || 0} · 失败 ${failedTotal}${skipped ? ` · 跳过 ${skipped}` : ""}`;
      rows.push({
        key: `web-${run.id}`,
        kind: "web",
        kindLabel: "Web 执行",
        id: run.id,
        statusText,
        statusClass: "fail",
        historical: false,
        current: true,
        covered: false,
        metrics,
        timeText: formatAgoText(run.started_at),
        route: `/e2e/runs?id=${run.id}`,
        titleAttr: `Web 执行 #${run.id}${run.suite_name ? `「${run.suite_name}」` : ""}${run.project_name ? ` · 项目：${run.project_name}` : ""}\n状态：${statusText}（待处理）\n${metrics}${run.error_summary ? `\n错误摘要：${run.error_summary}` : ""}\n开始时间：${run.started_at ? formatDateTime(run.started_at) : "—"}`,
        startedAt: parseBackendTime(run.started_at),
        wideOnly: false,
      });
    }
    for (const row of anomalies.api.unresolved) {
      if (seenApi.has(row.id)) continue;
      const infraFailed = (row.failed || 0) === 0;
      const skipped = (row.skipped_stale || 0) + (row.skipped_conflict || 0);
      const statusText = infraFailed ? "执行异常" : "执行失败";
      const metrics = infraFailed
        ? `未产生用例结果${skipped ? ` · 跳过 ${skipped}` : ""}`
        : `通过 ${row.passed || 0} · 失败 ${row.failed || 0}${skipped ? ` · 跳过 ${skipped}` : ""}`;
      rows.push({
        key: `api-${row.id}`,
        kind: "api",
        kindLabel: "接口执行",
        id: row.id,
        statusText,
        statusClass: "fail",
        historical: false,
        current: true,
        covered: false,
        metrics,
        timeText: formatAgoText(row.started_at),
        route: `/executions?id=${row.id}`,
        titleAttr: `接口执行 #${row.id}${row.name ? `「${row.name}」` : ""}${row.project_name ? ` · 项目：${row.project_name}` : ""}\n状态：${statusText}（待处理）\n${metrics}${row.error_summary ? `\n错误摘要：${row.error_summary}` : ""}\n开始时间：${row.started_at ? formatDateTime(row.started_at) : "—"}`,
        startedAt: parseBackendTime(row.started_at),
        wideOnly: false,
      });
    }
  }
  rows.sort((a, b) => {
    if (a.current !== b.current) return a.current ? -1 : 1;
    return b.startedAt - a.startedAt || b.id - a.id;
  });
  return rows.slice(0, 6).map((row, index) => ({ ...row, wideOnly: index >= 4 }));
});

const recentExecState = computed<"loading" | "error" | "empty" | "ok">(() => {
  if (e2eFeedState.value === "loading" || apiFeedState.value === "loading") return "loading";
  if (feedsBothError.value) return "error";
  // 方案 71：单域失败且另一域无记录时不得显示「暂无执行记录」假空态（错误源优先暴露）
  if (recentExecRows.value.length === 0 && (apiFeedState.value === "error" || e2eFeedState.value === "error")) return "error";
  if (recentExecRows.value.length === 0) return "empty";
  return "ok";
});

const latestFailedPill = computed<LatestFailedPill | null>(() => {
  // 方案 71：「最近失败」= 全量最新一条失败/error（按开始时间），与「失败 N 次」入口及最近执行一致；
  // 当前未解决异常由 NOW/待办单独承载，不再用更早的未解决异常冒充「最近失败」。
  const target = latestFailedTarget.value;
  if (!target) return null;
  const current = target.kind === "web" ? currentWebIds.value.has(target.id) : currentApiIds.value.has(target.id);
  const degraded = anomalyView.value?.degraded === true;
  return {
    id: target.id,
    kind: target.kind,
    route: target.route,
    current,
    unknown: degraded && !current,
    covered: current ? false : target.covered,
  };
});

const recentFootText = computed(() => {
  if (recentTab.value === "exec") return "待处理置顶；其余按时间倒序；旧失败：后来已通过/没通过";
  return `最近操作 ${visibleRecentRows.value.length} 条 · 按时间倒序`;
});

const recentFootActionLabel = computed(() => {
  if (recentTab.value !== "exec") return "全部记录 →";
  // 「全部 Web 执行 →」/「全部接口执行 →」：明确域名，避免「全部执行」被误读为混合总表
  return allExecRoute.value.startsWith("/executions") ? "全部接口执行 →" : "全部 Web 执行 →";
});

function setQueueFilter(kind: typeof queueFilter.value) {
  queueFilter.value = kind;
}
function toggleQueueAll() {
  if (queueFilter.value !== "all") {
    queueFilter.value = "all";
    showAllQueue.value = true;
    return;
  }
  showAllQueue.value = !showAllQueue.value;
}
function toggleGovDetail() {
  showGovDetail.value = !showGovDetail.value;
}
function scrollToQueue() {
  queueFilter.value = "all";
  showAllQueue.value = true;
  void nextTick(() => {
    const el = document.getElementById("queue");
    el?.scrollIntoView({ behavior: "smooth", block: "center" });
  });
}
function setRecentTab(tab: "exec" | "ops") {
  recentTab.value = tab;
}
function recentFootAction() {
  if (recentTab.value === "exec") go(allExecRoute.value);
  else openRecentDrawer();
}
const recentFoldedCount = computed(() => recentFolded.value.reduce((sum, group) => sum + group.count, 0));

async function refreshRecentExecNow() {
  // 方案 71 修复：旧实现外层先置 execRefreshing=true 再调 refreshExecNow()，被内层 `if (execRefreshing) return` 拦截 → 按钮完全无效；
  // 统一由 refreshExecNow 负责置位/复位/请求（按钮 :disabled 已防重复点击）。
  await refreshExecNow();
}

function openJobsDrawer() {
  jobsDrawerVisible.value = true;
  if (jobsState.value !== "ok" || runningJobs.value.length === 0) void refreshJobsNow();
}



function padIndex(value: number): string {
  return String(value).padStart(2, "0");
}
const activeQueueFilterLabel = computed(() => queueTabs.value.find((tab) => tab.key === queueFilter.value)?.label || "全部");
const activeQueueFilterSummary = computed(() => {
  // 治理 5 类合并为 1 行展示；按项/类说清，避免 Tab 数字（5）与可见行数（1）被读成矛盾
  if (queueFilter.value === "gov") return `质疑点 · ${governanceRows.value.length} 类合并 1 行`;
  return `${activeQueueFilterLabel.value} · ${queueRowsFiltered.value.length} 项`;
});

interface ProjectLatestTarget {
  id: number;
  kind: "web" | "api";
  label: string;
  cls: "ok" | "fail" | "warn" | "running" | "neutral";
  route: string;
}
function projectLatestTarget(project: DashboardProject): ProjectLatestTarget | null {
  const web = project.latest_web_run;
  const api = project.latest_api_execution;
  const candidates: { kind: "web" | "api"; run: NonNullable<typeof web> }[] = [];
  if (web) candidates.push({ kind: "web", run: web });
  if (api) candidates.push({ kind: "api", run: api });
  if (!candidates.length) return null;
  candidates.sort((a, b) => parseBackendTime(b.run.started_at) - parseBackendTime(a.run.started_at) || b.run.id - a.run.id);
  const picked = candidates[0];
  const status = picked.run.status;
  let label = "未完成";
  let cls: ProjectLatestTarget["cls"] = "neutral";
  if (picked.kind === "web") {
    // 与最近执行同一套状态词：failed=执行失败、error=执行异常、queued/preparing/running=进行中
    if (status === "passed") {
      label = "全部通过";
      cls = "ok";
    } else if (status === "failed") {
      label = "执行失败";
      cls = "fail";
    } else if (status === "error") {
      label = "执行异常";
      cls = "fail";
    } else if (status === "cancelled") {
      label = "已取消";
    } else if (status === "interrupted") {
      label = "已中断";
    } else if (E2E_RUN_IN_PROGRESS.includes(status)) {
      label = E2E_RUN_IN_PROGRESS_LABELS[status] || "执行中";
      cls = "running";
    }
  } else {
    // 接口：completed 但有用例失败不得显示「全部通过」；failed 且无用例结果=执行异常
    if (status === "completed") {
      if ((picked.run.failed || 0) > 0) {
        label = "用例有失败";
        cls = "warn";
      } else {
        label = "全部通过";
        cls = "ok";
      }
    } else if (status === "failed") {
      if ((picked.run.failed || 0) > 0) {
        label = "执行失败";
        cls = "fail";
      } else {
        label = "执行异常";
        cls = "fail";
      }
    } else if (status === "cancelled") {
      label = "已取消";
    } else if (status === "running") {
      label = "执行中";
      cls = "running";
    } else if (status === "pending") {
      label = "等待中";
      cls = "running";
    }
  }
  return {
    id: picked.run.id,
    kind: picked.kind,
    label,
    cls,
    route: picked.kind === "web" ? `/e2e/runs?id=${picked.run.id}` : `/executions?id=${picked.run.id}`,
  };
}


onMounted(() => {
  document.addEventListener("visibilitychange", onVisibilityChange);
  startSlowTimer();
  void loadInitial();
});

onUnmounted(() => {
  stopAllTimers();
  document.removeEventListener("visibilitychange", onVisibilityChange);
});
</script>

<style scoped>
/* 工作台用全局设计令牌。抽屉和统计浮层会传送到 body，独立限定其内容。 */
.dashboard {
  --pad-x: 16px;
  --pad-y: 8px;
  --row-height: 30px;
  --gap: 8px;
  padding: 0 16px 8px;
  color: var(--app-text-secondary);
  font-size: 12px;
  line-height: 1.5;
  font-variant-numeric: tabular-nums;
  overflow-wrap: anywhere;
}
.dashboard *, .stat-info *, .record-drawer *, .jobs-drawer-body * { box-sizing: border-box; min-width: 0; }
.dashboard :is(b, strong, h2, .stat-num) { color: var(--app-text-primary); font-weight: 600; }
.dashboard small { font-size: 12px; }
.dashboard :is(.el-icon, .dot, .pdot) { flex: none; }
.dashboard .sep { margin: 0 4px; }
.dashboard :where(button:not(.el-button)), .record-drawer button:not(.el-button) {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 4px;
  min-height: 24px;
  padding: 0;
  border: 0;
  border-radius: var(--radius-sm);
  background: transparent;
  color: var(--app-text-primary);
  font: inherit;
  font-weight: 500;
  cursor: pointer;
  transition: color .12s, background-color .12s, border-color .12s;
}
.dashboard button:not(.el-button):where(:hover, :focus-visible):enabled,
.record-drawer button:not(.el-button):hover { color: var(--app-action-hover); }
.dashboard button:not(.el-button):active:enabled { background: var(--app-hover-bg); }
.dashboard button:not(.el-button):disabled { cursor: not-allowed; color: var(--app-text-secondary); background: var(--app-fill); }
.dashboard .btn, .dashboard .quick, .dashboard .link-btn-inline { white-space: nowrap; }
.dashboard :is(.link-btn-inline, .btn-ghost, .g-more) { color: var(--app-text-secondary); }
.dashboard button.btn-primary {
  padding: 0 16px;
  min-height: 34px;
  gap: 8px;
  color: var(--app-on-brand);
  background: var(--app-brand);
  font-weight: 600;
  font-size: 14px;
}
.dashboard button.btn-primary:enabled:is(:hover, :focus-visible) { background: var(--app-action-hover); color: var(--app-on-brand); }
.dashboard button.btn-primary:enabled:active { background: var(--app-action-pressed); }
.dashboard button.btn-secondary, .dashboard .chip-ai button {
  padding: 0 10px;
  min-height: 28px;
  border: 1px solid var(--app-border-strong);
  background: var(--app-card-bg);
}
.dashboard .btn-secondary:enabled:hover, .dashboard .chip-ai button:enabled:hover { border-color: var(--app-brand); }
.dashboard .el-button:not(.is-link) {
  --el-button-text-color: var(--app-text-primary);
  --el-button-border-color: var(--app-border-strong);
  border-radius: var(--radius-sm);
  min-height: 26px;
}
.dashboard .el-icon { font-size: 14px; }
.dashboard .abnormal, .dashboard .abnormal b, .dashboard .abnormal .stat-num,
.dashboard .q-count.red, .dashboard .q-icon.danger, .dashboard .now-error .focus-sub { color: var(--app-danger-text); }

/* 状态带 */
.topbar, .topbar-left, .topbar-right, .chip {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 4px 12px;
}
.topbar { padding: 4px 0; justify-content: space-between; }
.topbar-left .greet { font-size: 14px; color: var(--app-text-primary); font-weight: 600; }
.topbar-right { justify-content: flex-end; }
.chip { gap: 6px; }
.chip-ai { gap: 8px; }
.chip:has(.dot.fail), .chip-ai:has(.abnormal) { color: var(--app-danger-text); font-weight: 600; }
.chip-latency { color: var(--app-text-secondary); font-weight: 400; }
.chip-ai + .chip { padding-inline: 10px; border-inline: 1px solid var(--app-border); }
.dot, .pdot, .op-dot, .record-row .status-dot {
  display: inline-block;
  width: 6px;
  height: 6px;
  flex: none;
  border-radius: 50%;
  background: var(--app-border-strong);
}
.dot.ok { background: var(--app-success); }
.dot.fail, .pdot.fail { background: var(--app-danger); }
.dot.warn { background: var(--app-warning); }
.dot.running, .pdot.running { border: 1px solid var(--app-text-secondary); background: transparent; }
.chip.updated .dot { display: none; }
.grid { display: grid; grid-template-columns: repeat(12, minmax(0, 1fr)); gap: var(--gap); }
.span7 { grid-column: span 7; }
.span5 { grid-column: span 5; }
.stack { display: flex; flex-direction: column; gap: var(--gap); }
.card {
  display: flex;
  flex-direction: column;
  border: 1px solid var(--app-border);
  padding: var(--pad-y) var(--pad-x);
  background: var(--app-card-bg);
  border-radius: var(--radius-md);
}
.card-head, .card-title, .resume-top, .recent-head-actions {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  min-height: 24px;
  gap: 4px 8px;
}
.card-head { justify-content: space-between; }
.card-title { font-size: 15px; font-weight: 600; color: var(--app-text-primary); }
.card-title .ic { font-size: 17px; color: var(--app-text-secondary); }
.card-hint { color: var(--app-text-secondary); font-size: 12px; font-weight: 400; }
.dashboard :is(.icon-btn, .icon-refresh) { width: 24px; color: var(--app-text-secondary); }
.dashboard :is(.icon-btn, .icon-refresh):hover { background: var(--app-hover-bg); }

/* NOW 的主动作跟随当前任务，长标题与状态说明允许自然换行。 */
.focus { border-left: 3px solid var(--app-brand); }
.focus-body { flex: 1; display: flex; align-items: center; gap: 12px; }
.focus-main { flex: 1; }
.focus-top, .focus-headline, .focus-impact, .focus-links {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 4px 8px;
}
.eyebrow { font-weight: 500; }
.focus-badge, .hist-tag, .dashboard button.st-chip {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 0 6px;
  min-height: 20px;
  border-radius: var(--radius-sm);
  font-size: 12px;
  font-weight: 500;
}
.focus-badge.amber, .dashboard .st-chip.warn, .hist-tag.current {
  color: var(--app-review-text);
  background: var(--app-review-bg);
}
.focus-badge.red { color: var(--app-danger-text); background: var(--app-error-bg); }
.focus-badge.green { color: var(--app-success-text); background: var(--app-fill); }
.focus-headline { gap: 4px 16px; margin: 6px 0; }
.focus h2 { margin: 0; font-size: 21px; line-height: 1.3; }
.now-anomaly h2 { font-size: 19px; }
.focus h2 .big { font-size: 28px; font-weight: 700; line-height: 1.2; }
.focus h2 .unit { font-size: 16px; font-weight: 500; }
.focus-sub { font-size: 13px; line-height: 20px; color: var(--app-text-primary); }
.focus-impact, .focus-links .focus-sub { color: var(--app-text-secondary); font-size: 12px; line-height: 18px; }
.focus-impact { gap: 4px; margin-top: 2px; flex-wrap: nowrap; }
.focus-links { margin-top: 4px; column-gap: 12px; }
.focus-signal {
  flex: 0 0 144px;
  display: grid;
  gap: 4px;
  border-left: 1px solid var(--app-border);
  padding-left: 12px;
}
.sig-bars { display: flex; gap: 2px; align-items: center; }
.dashboard .sig-bar { flex: 0 1 14px; position: relative; min-height: 28px; }
.sig-bar::before {
  content: "";
  display: grid;
  place-items: center;
  width: 100%;
  height: 20px;
  background: var(--app-hover-bg);
  color: var(--app-text-secondary);
  line-height: 1;
}
.sig-bar:first-child::before { border-radius: var(--radius-sm) 0 0 var(--radius-sm); }
.sig-bar:last-child::before { border-radius: 0 var(--radius-sm) var(--radius-sm) 0; }
.sig-bar.ok::before { content: "✓"; }
.sig-bar.fail::before { content: "×"; color: var(--app-on-brand); background: var(--app-danger-text); }
.sig-bar.hist::before { content: "↗"; color: var(--app-text-primary); }
.sig-bar.old::before { content: "×"; color: var(--app-text-primary); }
.sig-bar.neutral::before { content: "–"; background: var(--app-border-light); color: var(--app-text-secondary); }
.sig-bar:hover::before { outline: 1px solid var(--app-brand); }
.sig-legend { color: var(--app-text-primary); }
.focus-foot {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
  padding-top: 6px;
  border-top: 1px solid var(--app-border);
  margin-top: 8px;
}
.dashboard button.prepare-now {
  gap: 5px;
  padding-inline: 8px;
  min-height: 32px;
  color: var(--app-brand);
  background: var(--app-info-surface);
  border: 1px solid var(--app-info-border);
  white-space: nowrap;
}
.dashboard button.prepare-now:is(:hover,:focus-visible) { border-color: currentColor; }
.dashboard button.quick {
  gap: 6px;
  flex: auto;
  padding-inline: 6px;
  min-height: 32px;
  background: var(--app-bg);
  border: 1px solid var(--app-border);
}
.q-ic, .st-icon, .q-icon { display: inline-flex; color: var(--app-text-secondary); }
:is(.q-ic, .st-icon, .q-icon) .el-icon { font-size: 16px; }
.dashboard button.quick:enabled:is(:hover, :focus-visible) {
  background: var(--app-info-surface);
  border-color: var(--app-info-border);
  color: var(--app-action-hover);
}
.quick:is(:hover, :focus-visible) .q-ic { color: inherit; }
.dashboard button.quick:enabled:active { background: var(--app-border); border-color: var(--app-text-secondary); color: var(--app-text-primary); }

/* 统计环沿用运行级口径，零分母不画通过弧；未通过可能还包括取消、中断。 */
.pulse { gap: 4px; }
.pulse-top, .pulse-stats { display: flex; align-items: center; flex: 1; }
.pulse-top { gap: 12px; }
.ring-wrap { width: 80px; height: 80px; flex: none; position: relative; }
.ring-wrap svg { width: 100%; height: 100%; transform: rotate(-90deg); }
.ring-wrap circle { fill: none; stroke-width: 4; }
.ring-bg { stroke: var(--app-border); }
.ring-fg { stroke: var(--app-success-text); }
:is(.in-progress, .has-failures, .partial-rate) .ring-fg { stroke: var(--app-text-secondary); }
.no-rate .ring-fg { stroke: transparent; }
.ring-center {
  position: absolute;
  inset: 0;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  line-height: 1.25;
}
.ring-center b { font-size: 18px; letter-spacing: -.5px; }
.dashboard .pstat {
  flex: 1;
  display: flex;
  align-items: center;
  justify-content: center;
  flex-direction: column;
  gap: 2px;
  color: var(--app-text-secondary);
}
.dashboard .pstat.abnormal { color: var(--app-danger-text); }
.dashboard .pstat + .pstat { border-left: 1px solid var(--app-border); border-radius: 0; }
.pstat .v { font-size: 22px; line-height: 1.2; }
.pstat small { margin-left: 4px; font-weight: 400; color: var(--app-text-secondary); }
.dashboard button.pstat:hover .v { text-decoration: underline; text-underline-offset: 3px; }
.pulse-split, .pulse-recent { display: flex; align-items: center; flex-wrap: wrap; gap: 4px 8px; }
.pulse-sub { line-height: 20px; }
.pulse-split { border-top: 1px solid var(--app-border); padding-top: 4px; justify-content: space-between; }
.dashboard .pulse-split b { font-weight: 500; }
.dashboard .rpill { color: var(--app-text-secondary); }
.rpill::before { content: "✓"; }
.rpill.red::before { content: "×"; }
.dashboard button.rpill.red:not(.hist) { color: var(--app-danger-text); }
.stat-info { color: var(--app-text-secondary); font-size: 12px; line-height: 1.6; overflow-wrap: anywhere; }
.stat-info p { margin: 0 0 8px; }
.stat-info b { color: var(--app-text-primary); }
.stat-info .info-note { padding-top: 8px; border-top: 1px solid var(--app-border); }

/* 待办与治理明细。横向空间优先给完整名称和影响说明。 */
.qtabs, .tabs { display: flex; align-items: center; flex-wrap: wrap; }
.qtabs { padding: 2px; background: var(--app-bg); border-radius: var(--radius-sm); }
.dashboard .qtab { min-height: 26px; padding-inline: 6px; color: var(--app-text-secondary); white-space: nowrap; font-weight: 400; }
.dashboard .qtab b { font-weight: 500; color: inherit; }
.dashboard .qtab.on { background: var(--app-card-bg); color: var(--app-brand); font-weight: 600; box-shadow: var(--shadow-sm); }
.q-list { display: flex; flex-direction: column; margin: 2px 0; }
.queue:has(.queue-toggle-all) .q-list { flex: 1; }
.q-row, .gov-sub {
  display: grid;
  align-items: center;
  grid-template-columns: 20px 20px minmax(0, 1fr) auto;
  gap: 8px;
  padding-block: 6px;
  min-height: 54px;
  flex: auto;
}
.q-row + .q-row, .gov-sub + .gov-sub { border-top: 1px solid var(--app-border-light); }
.q-row:hover, .gov-sub:hover, .proj-row:hover { background: var(--app-fill); }
.q-name, .q-count, .gs-name { font-weight: 600; font-size: 14px; color: var(--app-text-primary); }
.q-count { margin-left: 8px; font-size: 13px; }
.q-meta { display: block; margin-top: 2px; }
.dashboard .q-row button, .dashboard .gov-sub button { min-height: 32px; padding-inline: 4px; }
.g-more[aria-expanded=true] .el-icon { transform: rotate(90deg); }
.gov-detail { margin-left: 28px; border-block: 1px solid var(--app-border); padding-bottom: 8px; }
.gov-sub { grid-template-columns: minmax(0, 1fr) auto; gap: 0 8px; }
.gov-sub .btn { grid-area: 1 / 2 / 3; }
.gs-name { font-size: 13px; }
.gov-note, .ledger-notes, .ops-note, .record-note { padding-top: 8px; line-height: 1.6; }
.q-foot, .recent-foot, .proj-foot, .proj-note, .pipe-note {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 4px 8px;
  border-top: 1px solid var(--app-border);
  padding-top: 4px;
}
.q-foot .link-btn-inline, .recent-foot .link-btn-inline, .proj-foot .link-btn-inline { flex: none; }

/* 近期记录为回顾，只有当前失败、异常和待人工处理项使用信号色。 */
.resume { display: grid; grid-template-columns: minmax(0,1fr) auto; gap: 0 8px; align-content: start; }
.resume-top { grid-column: 1 / -1; margin-bottom: 4px; }
.resume-obj { display: contents; }
.resume-obj .btn { grid-area: 2 / 2 / 4; align-self: center; }
.resume-sub { display: flex; align-items: center; gap: 8px; }
.resume-obj .trunc { color: var(--app-text-primary); font-size: 14px; font-weight: 600; }
.recent { flex: 1; }
.tabs { border-bottom: 1px solid var(--app-border); gap: 16px; }
.dashboard .tab { position: relative; min-height: 30px; }
.dashboard .tab.on { font-weight: 600; color: var(--app-brand); }
.tab.on::after { content: ""; position: absolute; inset: auto 0 -1px; height: 2px; background: var(--app-brand); }
.prio-pill { margin-left: auto; }
.dashboard .exec-row, .dashboard .op-row {
  width: 100%;
  display: flex;
  justify-content: flex-start;
  align-items: center;
  min-height: var(--row-height);
  text-align: left;
  border-radius: 0;
  gap: 2px 8px;
  padding: 4px 0;
  color: var(--app-text-secondary);
  font-weight: 400;
}
.dashboard .exec-row { flex-wrap: wrap; }
.dashboard .exec-row + .exec-row, .dashboard .op-row + .op-row { border-top: 1px solid var(--app-border-light); }
.dashboard :is(.op-row,.exec-row):hover, .record-drawer .record-row:hover { background: var(--app-fill); }
.exec-kind, .exec-id, .exec-state, .hist-tag, .exec-time, .op-time, .record-ago { white-space: nowrap; }
.exec-kind { width: 54px; color: var(--app-text-primary); font-weight: 500; }
.exec-id, .exec-state.running { font-weight: 600; color: var(--app-text-primary); }
.exec-state { display: inline-flex; align-items: center; gap: 4px; }
.exec-state.warn, .exec-state.fail:not(.historical) { color: var(--app-danger-text); font-weight: 600; }
.hist-tag:not(.current) { background: var(--app-bg); }
.exec-time, .op-time { margin-left: auto; }
.recent-foot { margin-top: auto; line-height: 16px; }
.spinning { animation: sd-spin .9s linear infinite; }
@keyframes sd-spin { to { transform: rotate(360deg); } }

/* 独立资产统计，不绘制表示数量流转的连线。 */
.pipeline-card .card-head { display: grid; grid-template-columns: minmax(0,1fr) auto; gap: 4px; }
.pipe-sum { display: contents; }
.pipe-summary { display: flex; flex-wrap: wrap; gap: 4px 16px; grid-row: 2; grid-column: 1 / -1; }
.pipe-summary b { margin-left: 4px; font-size: 14px; }
.pipe {
  flex: 1;
  display: grid;
  grid-template-columns: repeat(5, minmax(0, 1fr));
  align-content: center;
  margin: 8px 0;
}
.station { display: grid; grid-template-columns: auto auto; align-content: start; justify-content: center; align-items: center; gap: 4px 6px; }
.station + .station { border-left: 1px solid var(--app-border); }
.st-label { font-size: 13px; font-weight: 500; color: var(--app-text-primary); }
.hot-tag { font-size: 12px; font-weight: 400; color: var(--app-text-secondary); }
.dashboard .st-total, .st-chips { grid-column: 1 / -1; }
.dashboard .st-total { padding: 4px 0; font-size: 23px; font-weight: 600; line-height: 1.25; }
.st-chips { display: flex; flex-direction: column; align-items: center; gap: 4px; }
.dashboard button.st-chip { min-height: 24px; }
.dashboard .st-chip:not(.warn) { font-weight: 400; color: var(--app-text-secondary); }
.dashboard button.st-chip.danger { color: var(--app-danger-text); }
.dashboard :is(.st-chip,.st-total,.matrix-num,.matrix-asset-link,.proj-name,.proj-right):hover { text-decoration: underline; text-underline-offset: 2px; }
.pipe-note { align-items: flex-start; justify-content: flex-start; padding-top: 8px; }
.pipe-note .el-icon { margin-top: 2px; }
.asset-ledger { margin-top: 12px; }
.asset-matrix { width: 100%; border-collapse: collapse; table-layout: fixed; }
.asset-matrix :is(th, td) { padding: 4px 2px; text-align: left; border-block: 1px solid var(--app-border); }
.asset-matrix .num { text-align: right; }
.asset-matrix button { min-width: min(28px,100%); }
.asset-matrix .total { font-weight: 600; }
.ledger-notes p { margin: 4px 0; }

/* 项目名和统计长文本可折行，最近执行保留独立跳转。 */
.proj-list { flex: 1; }
.proj-row { display: flex; align-items: center; flex-wrap: wrap; gap: 0 4px; padding: 1px 0; min-height: 28px; line-height: 16px; }
.proj-row:first-child { display: grid; grid-template-columns: minmax(0,1fr) auto; }
.proj-row:first-child .proj-meta { grid-row: 2; grid-column: 1 / -1; }
.proj-meta { letter-spacing: -.1px; }
.proj-row + .proj-row { border-top: 1px solid var(--app-border-light); }
.dashboard .proj-name { justify-content: flex-start; text-align: left; font-weight: 600; }
.dashboard .proj-right { display: inline-flex; gap: 4px; align-items: center; margin-left: auto; color: var(--app-text-secondary); font-weight: 400; }
.proj-note, .proj-foot { padding-top: 0; }
.proj-note { flex-wrap: wrap; }
.proj-empty, .q-empty, .panel-error, .sd-empty, .sd-loading {
  display: flex;
  flex: 1;
  align-items: center;
  justify-content: center;
  flex-direction: column;
  gap: 6px;
  padding: 16px 0;
  text-align: center;
}
.proj-empty .sd-empty { flex: none; }
.q-empty .empty-ic { color: var(--app-success-text); }
.sd-skeleton-row { height: 36px; margin: 8px 0; background: var(--app-bg); border-radius: var(--radius-sm); }
.error-banner, .ai-alert { margin-top: 8px; border-radius: var(--radius-md); }
.dashboard .el-alert { background: var(--app-card-bg); border: 1px solid var(--app-border); }
.error-banner-body, .work-warning, .feed-error-row { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.error-list, .work-error-list { margin: 4px 0; padding-left: 18px; text-align: left; }
.panel-error-title, .error-source { font-weight: 600; color: var(--app-danger-text); }
.work-warning, .feed-error-row { color: var(--app-danger-text); margin-top: 6px; }
.error-banner :deep(.el-alert__description), .error-banner :deep(.el-alert__title) { color: var(--app-danger-text); }
.ai-alert :deep(.el-alert__title) { color: var(--app-text-secondary); }
.ai-alert :deep(.el-alert__content) { display: flex; align-items: center; gap: 6px 14px; flex-wrap: wrap; }
.ai-alert :deep(.el-alert__description) { margin: 0; }

/* 抽屉 */
.record-drawer, .jobs-drawer-body, .jobs-drawer-head, .empty-hint {
  color: var(--app-text-secondary);
  font-size: 13px;
  line-height: 1.55;
  overflow-wrap: anywhere;
}
.record-head, .jobs-drawer-head, .job-head, .job-foot, .stalled-row, .stalled-main, .job-actions, .stalled-head {
  display: flex;
  gap: 4px 8px;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
}
.record-drawer .record-row {
  width: 100%;
  text-align: left;
  justify-content: flex-start;
  padding-block: 12px;
  border-radius: 0;
  border-bottom: 1px solid var(--app-border);
  gap: 10px;
}
.record-main { flex: 1; display: grid; gap: 4px; }
.record-sub, .record-ago, .record-note, .job-meta, .panel-hint { font-size: 12px; color: var(--app-text-secondary); }
.record-more, .empty-hint { padding: 16px; text-align: center; }
.job-row, .stalled-block, .stalled-row { padding-block: 12px; margin-top: 8px; border-top: 1px solid var(--app-border); }
.job-name { font-weight: 600; color: var(--app-text-primary); }
.stalled-head { justify-content: flex-start; color: var(--app-review-text); }
.stalled-main { justify-content: flex-start; }
.job-actions { margin-left: auto; }

/* 原断点与常显行数。通过间距适配短屏，不缩小文字和点击区域。 */
@media (width < 1600px) {
  .dashboard .wide-only { display: none; }
}
@media (min-width: 1600px) {
  .dashboard { --gap: 12px; --pad-y: 12px; --row-height: 34px; padding-inline: 20px; }
  .dashboard .narrow-only, .dashboard .queue-toggle-all { display: none; }
  .topbar { min-height: 48px; }
}
@media (max-width: 1400px) {
  .dashboard { --pad-x: 12px; --row-height: 28px; padding-inline: 12px; }
  .topbar-right { column-gap: 8px; }
  .chip-ai + .chip { padding-inline: 8px; }
  .dashboard button.quick { gap: 4px; padding-inline: 4px; }
  .focus-signal { flex-basis: 140px; }
}
@media (max-width: 1400px) and (max-height: 800px) {
  .dashboard { --pad-y: 6px; }
  .q-row { padding-block: 4px; }
  .focus-foot { margin-top: 4px; }
  .pipe { margin: 8px 0; align-content: start; }
  .dashboard .st-total { padding: 0; }
}
@media (max-width: 1180px) {
  .span7, .span5 { grid-column: span 12; }
  .stack { flex-direction: row; }
  .stack > .resume { flex: 1; }
  .stack > .recent { flex: 1.3; }
}
@media (max-width: 899px) {
  .stack, .focus-body { flex-direction: column; align-items: stretch; }
  .focus-signal { flex: auto; border-left: 0; padding-left: 0; display: flex; align-items: center; flex-wrap: wrap; gap: 4px 8px; }
  .sig-bars { width: 128px; }
  .pipe { row-gap: 12px; grid-template-columns: repeat(auto-fit,minmax(min(104px,100%),1fr)); }
  .q-foot, .proj-foot, .recent-foot { flex-wrap: wrap; }
  .focus-foot { display: grid; grid-template-columns: repeat(3,minmax(0,1fr)); }
}
@media (max-width: 767px) {
  .dashboard { padding-inline: 8px; --pad-x: 8px; }
  .topbar-right { justify-content: flex-start; }
  .dashboard :is(.btn,.link-btn-inline,.quick) { white-space: normal; }
  .focus-foot { grid-template-columns: repeat(auto-fit,minmax(min(112px,100%),1fr)); }
  .q-row { grid-template-columns: auto auto 1fr; }
  .q-row button { grid-column: 3; justify-self: start; }
  .gov-sub { display: flex; flex-direction: column; align-items: stretch; }
  .gov-detail { margin: 0; }
  .pulse-top, .pulse-stats, .resume-sub { flex-wrap: wrap; }
  .resume { display: flex; align-items: start; gap: 4px; }
  .resume-obj .btn { align-self: start; }
  .asset-matrix { table-layout: auto; }
}
@media (prefers-reduced-motion: reduce) {
  .dashboard button { transition: none; }
  .spinning { animation: none; }
}
</style>
