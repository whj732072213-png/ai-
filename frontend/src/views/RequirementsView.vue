<template>
  <div class="page">
    <div class="toolbar">
      <el-select v-model="projectId" placeholder="选择项目" style="width: 200px">
        <el-option label="全部项目" :value="0" />
        <el-option v-for="item in projects" :key="item.id" :label="item.name" :value="item.id" />
      </el-select>
      <el-select v-model="documentId" placeholder="选择文档" clearable style="width: 240px">
        <el-option v-for="item in documents" :key="item.id" :label="item.name" :value="item.id" />
      </el-select>
      <el-select v-model="reviewStatus" placeholder="复核状态" clearable style="width: 140px">
        <el-option v-for="opt in reviewStatusOptions" :key="opt.value" :label="opt.label" :value="opt.value" />
      </el-select>
      <el-button
        :type="reviewStatus === 'needs_review' ? 'warning' : 'default'"
        @click="togglePendingOnly"
      >
        {{ reviewStatus === 'needs_review' ? "仅看待复核 ✓" : "仅看待复核" }}
      </el-button>
      <el-select v-model="staleFilter" placeholder="数据状态" clearable style="width: 120px">
        <el-option label="仅已失效" :value="1" />
        <el-option label="生效中" :value="0" />
      </el-select>
      <el-button type="primary" :loading="analyzing" :disabled="!documentId" title="请先选择文档" @click="analyze(false)">AI 分析文档</el-button>
      <el-button :loading="analyzing" :disabled="!documentId" title="请先选择文档" @click="analyze(true)">重试失败分块</el-button>
      <el-button @click="loadRequirements">刷新</el-button>
      <el-button @click="sampleVisible = true">抽样复核</el-button>
      <el-button size="small" type="primary" :disabled="selection.length === 0" :loading="bulkGeneratingPoints" @click="bulkGeneratePoints">批量生成测试点</el-button>
      <el-button size="small" :disabled="selection.length === 0" @click="bulkReview('approve')">批量通过</el-button>
      <el-button size="small" :disabled="selection.length === 0" @click="bulkReview('reject')">批量驳回</el-button>
      <el-button size="small" type="danger" :disabled="selection.length === 0" @click="bulkRemove">批量删除</el-button>
      <span class="muted">已选 {{ selection.length }} 条</span>
    </div>
    <div v-if="reviewStatus === 'needs_review'" class="toolbar" style="margin: 4px 0">
      <span class="muted">
        当前仅显示「待复核」——AI 标注需人工确认的条目优先处理；点「仅看待复核 ✓」或清空复核状态查看全部。
      </span>
      <!-- 分层复核队列（复核报告 R2 拍板）：推断产出独立队列，与「信息不足」分开，避免全部混为阻塞 -->
      <el-radio-group v-model="reasoningFilter" size="small" @change="loadRequirements">
        <el-radio-button value="">全部待复核</el-radio-button>
        <el-radio-button value="inferred">推断（AI 推测）</el-radio-button>
        <el-radio-button value="unknown">信息不足</el-radio-button>
      </el-radio-group>
    </div>

    <el-alert v-if="analyzeMessage" :title="analyzeMessage" type="info" show-icon :closable="true" style="margin-bottom: 12px" />

    <el-card v-if="interruptedJob" shadow="never" style="margin-bottom: 12px">
      <div class="toolbar" style="margin: 0">
        <span>
          检测到上次分析已中断（任务 #{{ interruptedJob.id }}）：已完成
          {{ interruptedCheckpoints.succeeded }}/{{ interruptedCheckpoints.total }} 块，可从此断点继续。
        </span>
        <span>
          <el-button size="small" type="primary" :loading="analyzing" @click="resumeAnalysis">恢复分析</el-button>
          <el-button size="small" :loading="analyzing" @click="restartAnalysis">放弃并重新分析</el-button>
        </span>
      </div>
    </el-card>

    <el-card v-if="jobStatus" shadow="never" style="margin-bottom: 12px">
      <div class="toolbar" style="margin-bottom: 8px">
        <span>分析进度</span>
        <el-tag
          size="small"
          :type="interruptedJob || jobStatus === 'failed' ? 'danger' : jobStatus === 'succeeded' ? 'success' : 'info'"
        >
          {{ interruptedJob ? "已中断" : jobStatus === "running" ? "进行中" : jobStatus === "failed" ? "失败" : "完成" }}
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

    <el-table
      :data="requirements"
      v-loading="loading"
      size="small"
      max-height="calc(100vh - 330px)"
      @selection-change="(rows: any[]) => (selection = rows)"
    >
      <el-table-column type="selection" width="44" />
      <el-table-column prop="id" label="ID" width="56" />
      <el-table-column prop="module_name" label="模块" width="110" show-overflow-tooltip />
      <el-table-column prop="title" label="需求标题" min-width="180" show-overflow-tooltip>
        <template #default="{ row }">
          <span>{{ row.title }}</span>
          <el-tag v-if="row.stale" size="small" type="info" style="margin-left: 6px">已失效</el-tag>
          <el-tag v-if="(row.pending_clarification_count ?? 0) > 0" size="small" type="warning" style="margin-left: 6px">
            待澄清 {{ row.pending_clarification_count }}
          </el-tag>
        </template>
      </el-table-column>
      <el-table-column prop="document_name" label="来源文档" min-width="100" show-overflow-tooltip />
      <el-table-column label="可信度" width="110">
        <template #default="{ row }">
          <el-tooltip placement="top">
            <template #content>
              <div style="max-width: 320px">
                <div>{{ credibilityLevel(row).hint }}</div>
                <div class="muted" style="margin-top: 4px">下一步：{{ credibilityLevel(row).action }}</div>
              </div>
            </template>
            <el-tag size="small" :type="credibilityLevel(row).type">{{ credibilityLevel(row).label }}</el-tag>
          </el-tooltip>
        </template>
      </el-table-column>
      <el-table-column label="复核" width="100">
        <template #default="{ row }">
          <el-tag size="small" :type="reviewTagType(row.review_status)">{{ reviewLabel(row.review_status) }}</el-tag>
        </template>
      </el-table-column>
      <el-table-column label="下游" width="120">
        <template #header>
          <el-tooltip content="下游资产计数；点击数量可跳转查看，生成不会改变需求的复核状态" placement="top">
            <span>下游</span>
          </el-tooltip>
        </template>
        <template #default="{ row }">
          <span class="muted">测试点</span>
          <el-link
            class="downstream-link"
            type="primary"
            :underline="false"
            :disabled="(row.testpoint_count ?? 0) === 0"
            :title="(row.testpoint_count ?? 0) > 0 ? '查看该需求的测试点' : '该需求尚未生成测试点'"
            @click="goTestpoints(row)"
          >
            {{ row.testpoint_count ?? 0 }}
          </el-link>
          <span class="muted"> · 用例</span>
          <el-link
            class="downstream-link"
            type="primary"
            :underline="false"
            :disabled="(row.case_count ?? 0) === 0"
            :title="(row.case_count ?? 0) > 0 ? '查看该需求的测试用例' : '该需求尚未生成测试用例'"
            @click="goTestcases(row)"
          >
            {{ row.case_count ?? 0 }}
          </el-link>
        </template>
      </el-table-column>
      <el-table-column prop="priority" label="优先级" width="80" />
      <el-table-column label="操作" width="264" fixed="right">
        <template #default="{ row }">
          <el-button link type="primary" @click="openDetail(row)">详情</el-button>
          <el-button
            link
            :type="(row.testpoint_count ?? 0) > 0 ? 'warning' : 'primary'"
            :disabled="row.stale || row.review_status === 'needs_review'"
            :loading="generatingPointId === row.id"
            :title="
              row.stale
                ? '已失效需求不能再生成测试点'
                : row.review_status === 'needs_review'
                  ? '待复核需求请先确认后再生成'
                  : (row.testpoint_count ?? 0) > 0
                    ? `已生成 ${row.testpoint_count} 条测试点；重新生成会更新未锁定/未人工编辑的测试点`
                    : '按该需求生成测试点'
            "
            @click="generatePointsForRequirement(row)"
          >
            {{ (row.testpoint_count ?? 0) > 0 ? "重新生成" : "生成测试点" }}
          </el-button>
          <!-- A9 行内「通过」文案与抽屉统一为「通过并锁定」（已通过状态仍显示「已通过」） -->
          <el-button
            link
            type="success"
            :disabled="row.review_status === 'approved'"
            :loading="rowReviewingId === row.id"
            :title="row.review_status === 'approved' ? '已通过（已锁定，重新分析不覆盖）' : '通过后锁定，重新分析不会覆盖'"
            @click="review(row, 'approve')"
          >
            {{ row.review_status === "approved" ? "已通过" : "通过并锁定" }}
          </el-button>
          <el-button
            link
            type="warning"
            :disabled="row.review_status === 'rejected'"
            :loading="rowReviewingId === row.id"
            :title="row.review_status === 'rejected' ? '已驳回' : '驳回后不会被重新生成覆盖'"
            @click="review(row, 'reject')"
          >
            {{ row.review_status === "rejected" ? "已驳回" : "驳回" }}
          </el-button>
          <el-button link type="danger" title="整链软删除：需求及其下游测试点/用例" @click="remove(row)">删除</el-button>
        </template>
      </el-table-column>
      <template #empty>
        <el-empty :description="requirementEmptyText" :image-size="70">
          <el-button v-if="hasRequirementFilters" size="small" @click="clearRequirementFilters">清空筛选</el-button>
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
      style="margin-top: 12px; justify-content: flex-end"
      @current-change="loadRequirements"
      @size-change="onSizeChange"
    />

    <el-drawer v-model="detailVisible" title="需求详情" size="60%">
      <template v-if="detail">
        <div class="toolbar" style="margin-bottom: 8px">
          <!-- B2 失效原因/时间：写列后按真实 stale_reason 展示，未知用「原因未记录」 -->
          <el-tag v-if="detail.requirement.stale" size="small" type="info">已失效 · {{ staleReasonLabel(detail.requirement.stale_reason) }}</el-tag>
          <span v-if="detail.requirement.stale && detail.requirement.stale_at" style="font-size: 12px; color: #909399; margin-left: 6px">
            失效时间 {{ formatStaleAt(detail.requirement.stale_at) }}
          </span>
          <el-button
            v-if="detail.requirement.superseded_by"
            link
            type="primary"
            @click="openDetailById(detail.requirement.superseded_by)"
          >
            跳转到现行需求 #{{ detail.requirement.superseded_by }}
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
          <el-button size="small" type="primary" :loading="reviewing" @click="reviewRequirementNow">AI 评审需求</el-button>
          <el-button
            v-if="detail.requirement.review_status !== 'approved'"
            size="small"
            type="success"
            @click="quickReview('approve')"
          >
            通过并锁定
          </el-button>
          <el-button
            v-if="detail.requirement.review_status !== 'rejected'"
            size="small"
            type="danger"
            plain
            @click="quickReview('reject')"
          >
            驳回
          </el-button>
          <!-- §2 重新开放并拆分：受保护（已复核/已驳回/人工编辑/锁定）且未失效的需求可显式重新开放拆分 -->
          <el-tooltip
            v-if="!detail.requirement.stale"
            :content="
              resplitProtected
                ? '该需求已复核/人工编辑，重新开放拆分将使其失效并拆为子需求，需人工确认'
                : '基于原文块重新拆解该需求'
            "
            placement="top"
          >
            <span>
              <el-button
                size="small"
                type="warning"
                :plain="!resplitProtected"
                :loading="resplitting"
                @click="openResplit"
              >
                {{ resplitProtected ? "重新开放并拆分" : "拆得更细" }}
              </el-button>
            </span>
          </el-tooltip>
          <el-button
            size="small"
            :disabled="(detail.requirement.testpoint_count ?? 0) === 0"
            @click="goTestpoints(detail.requirement)"
          >
            查看测试点（{{ detail.requirement.testpoint_count ?? 0 }}）
          </el-button>
          <el-button
            size="small"
            :disabled="(detail.requirement.case_count ?? 0) === 0"
            @click="goTestcases(detail.requirement)"
          >
            查看用例（{{ detail.requirement.case_count ?? 0 }}）
          </el-button>
        </div>
        <el-descriptions :column="3" size="small" border style="margin-bottom: 12px">
          <el-descriptions-item label="来源文档">{{ detail.requirement.document_name || "-" }}</el-descriptions-item>
          <el-descriptions-item label="依据">
            <el-tooltip :content="reasoningHint(detail.requirement.reasoning_type)" placement="top">
              <span>{{ reasoningLabel(detail.requirement.reasoning_type) }}</span>
            </el-tooltip>
          </el-descriptions-item>
          <el-descriptions-item label="复核">{{ reviewLabel(detail.requirement.review_status) }}</el-descriptions-item>
          <el-descriptions-item label="下游测试点">{{ detail.requirement.testpoint_count ?? 0 }}</el-descriptions-item>
          <el-descriptions-item label="下游用例">{{ detail.requirement.case_count ?? 0 }}</el-descriptions-item>
          <el-descriptions-item label="锁定">{{ detail.requirement.locked ? "是（重新分析不覆盖）" : "否" }}</el-descriptions-item>
          <el-descriptions-item label="Prompt 版本">{{ detail.requirement.prompt_version || "待回溯" }}</el-descriptions-item>
        </el-descriptions>
        <el-alert :type="credibilitySummary.type" :closable="false" show-icon style="margin-bottom: 12px">
          <template #title>{{ credibilitySummary.title }}</template>
          <div class="muted" style="line-height: 1.6">{{ credibilitySummary.action }}</div>
        </el-alert>
        <el-form :model="editForm" label-width="90px">
          <el-form-item label="标题"><el-input v-model="editForm.title" /></el-form-item>
          <el-form-item label="模块"><el-input v-model="editForm.module_name" /></el-form-item>
          <el-form-item label="优先级">
            <el-select v-model="editForm.priority" style="width: 120px">
              <el-option v-for="p in ['P0', 'P1', 'P2', 'P3']" :key="p" :label="p" :value="p" />
            </el-select>
          </el-form-item>
          <el-form-item label="描述"><el-input v-model="editForm.description" type="textarea" :rows="3" /></el-form-item>
          <el-form-item>
            <el-button type="primary" @click="saveEdit">保存修改</el-button>
          </el-form-item>
        </el-form>

        <h4>业务规则</h4>
        <el-table :data="detail.rules" size="small" max-height="240">
          <el-table-column prop="name" label="规则" min-width="200" />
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

        <h4>需求证据</h4>
        <el-empty v-if="detail.evidence.length === 0" description="无证据（AI 未给出原文引用）" :image-size="60" />
        <el-timeline v-else>
          <el-timeline-item v-for="item in detail.evidence" :key="item.id">
            <div>{{ item.quote }}</div>
            <div class="muted">{{ item.section }} 第{{ item.page ?? "-" }}页</div>
          </el-timeline-item>
        </el-timeline>

        <h4>待澄清 / 质疑点</h4>
        <el-empty v-if="detail.clarifications.length === 0" description="无待澄清问题" :image-size="60" />
        <el-table v-else :data="detail.clarifications" size="small" max-height="280">
          <el-table-column label="类型" width="110">
            <template #default="{ row }">
              <el-tag size="small" :type="clarificationTagType(row.kind)">{{ clarificationLabel(row.kind) }}</el-tag>
            </template>
          </el-table-column>
          <el-table-column label="问题" min-width="220">
            <template #default="{ row }">{{ sanitizeUserText(row.question) }}</template>
          </el-table-column>
          <el-table-column label="为什么质疑" min-width="180">
            <template #default="{ row }">
              <span class="muted">{{ clarificationReasonText(row.reason_text || row.reason, row.kind) }}</span>
            </template>
          </el-table-column>
          <el-table-column label="状态" width="90">
            <template #default="{ row }">
              <el-tag size="small" :type="clarificationStatusTagType(row.status)">{{ clarificationStatusLabel(row.status) }}</el-tag>
            </template>
          </el-table-column>
          <el-table-column label="操作" width="210">
            <template #default="{ row }">
              <el-button v-if="row.kind === 'duplicate' && row.reason?.startsWith('duplicate_of=')" link type="warning" @click="mergeDuplicate(row)">
                合并到 {{ targetRequirementTitle(row) }}
              </el-button>
              <el-button v-if="row.status === 'open'" link type="primary" @click="resolve(row, 'resolved')">已解决</el-button>
              <el-button v-if="row.status === 'open'" link type="info" @click="resolve(row, 'closed')">忽略</el-button>
              <el-button v-if="row.status !== 'open'" link type="info" @click="resolve(row, 'open')">重新打开</el-button>
            </template>
          </el-table-column>
        </el-table>
      </template>
    </el-drawer>

    <el-dialog
      v-model="resplitDialogVisible"
      :title="resplitReopen ? '重新开放并拆分（预览）' : '拆得更细（预览确认）'"
      width="780px"
      append-to-body
    >
      <template v-if="resplitPreview">
        <el-alert type="info" :closable="false" show-icon style="margin-bottom: 12px">
          <template #title>
            将基于原文块 #{{ resplitPreview.source?.chunk_index ?? "-" }}（{{ resplitPreview.source?.section || "未分节" }}）重新拆解「{{ resplitPreview.source?.title }}」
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
    <el-dialog v-model="childrenVisible" title="拆分子需求" width="640px" append-to-body>
      <el-table
        :data="detail?.requirement.split_into || []"
        size="small"
        :row-style="{ cursor: 'pointer' }"
        @row-click="(row: any) => openChildDetail(row.id)"
      >
        <el-table-column prop="id" label="ID" width="64" />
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
  </div>
</template>

<script setup lang="ts">
import { ElMessage, ElMessageBox } from "element-plus";
import { computed, onMounted, onUnmounted, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";

import { listProjectDocuments, type DocumentItem } from "@/api/documents";
import { getJob, retryJob } from "@/api/jobs";
import { runQualityCheck } from "@/api/quality";
import { listProjects, type Project } from "@/api/projects";
import {
  analyzeDocument,
  bulkDeleteRequirements,
  bulkReviewRequirements,
  deleteRequirement,
  getAnalyzeStatus,
  getRequirement,
  listRequirements,
  mergeRequirement,
  resplitRequirement,
  type ResplitPreview,
  previewAnalysis,
  reviewRequirement,
  updateClarification,
  updateRequirement,
  type Requirement,
} from "@/api/requirements";
import {
  clarificationReasonText,
  credibilityLevel,
  REVIEW_STATUS_MAP,
  reasoningHint,
  reasoningLabel,
  reasoningTagType,
  reviewLabel,
  reviewTagType,
  ruleTypeLabel,
  sanitizeUserText,
  staleReasonLabel,
} from "@/utils/labels";
import SampleReviewDialog from "@/components/SampleReviewDialog.vue";

const reviewStatusOptions = Object.entries(REVIEW_STATUS_MAP)
  .filter(([value]) => value !== "generated")
  .map(([value, spec]) => ({ value, label: spec.label }));
import { generateBulkTestpoints, generateRequirementTestpoints } from "@/api/testpoints";

const route = useRoute();
const router = useRouter();
const projects = ref<Project[]>([]);
const documents = ref<DocumentItem[]>([]);
const projectId = ref<number | null>(null);
const documentId = ref<number | null>(null);
const reviewStatus = ref(
  typeof route.query.review_status === "string" ? route.query.review_status : "needs_review",
);
// 分层复核队列（复核报告 R2 拍板）：待复核视图内按依据类型分子队列
const reasoningFilter = ref<"" | "inferred" | "unknown">("");
const staleFilter = ref<number | null>(null);
const requirements = ref<Requirement[]>([]);
const requirementPage = ref(1);
const requirementPageSize = ref(20);
const hasRequirementFilters = computed(
  () => Boolean(documentId.value || reviewStatus.value || staleFilter.value !== null),
);
const requirementEmptyText = computed(() =>
  hasRequirementFilters.value
    ? "当前筛选条件下没有需求，可清空筛选后查看全部"
    : "暂无需求，先选择文档并点击「AI 分析文档」",
);
function clearRequirementFilters() {
  documentId.value = null;
  reviewStatus.value = "";
  staleFilter.value = null;
  requirementPage.value = 1;
}
const requirementTotal = ref(0);
const selection = ref<Requirement[]>([]);
const loading = ref(false);
const analyzing = ref(false);
const analyzeMessage = ref("");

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

const detailVisible = ref(false);
const sampleVisible = ref(false);

function onSampleOpen(row: any) {
  sampleVisible.value = false;
  openDetail(row);
}

const generatingPointId = ref<number | null>(null);

/** 下游列表深链：带项目 + 需求，目标页按需求过滤；project_id 缺失时用 0（全部项目）。 */
function downstreamQuery(row: Requirement): Record<string, string> {
  return {
    project_id: String(row.project_id ?? 0),
    requirement_id: String(row.id),
  };
}

function goTestpoints(row: Requirement) {
  if ((row.testpoint_count ?? 0) === 0) return;
  router.push({ path: "/testpoints", query: downstreamQuery(row) });
}

function goTestcases(row: Requirement) {
  if ((row.case_count ?? 0) === 0) return;
  router.push({ path: "/testcases", query: downstreamQuery(row) });
}

/** docs/17 体验优化 B：生成前预期管理——会话内首次生成时说明「LLM 产出需人工复核」的机制 */
let genExpectationShown = false;

async function ensureGenerationExpectation() {
  if (genExpectationShown) return;
  try {
    await ElMessageBox.confirm(
      "AI 将调用大模型生成内容：无原文依据 / 推断的内容会被标记为「待复核」，需人工确认后才建议批量通过。生成结果不会自动改变需求复核状态。",
      "生成前说明",
      { type: "info", confirmButtonText: "继续生成", cancelButtonText: "取消" },
    );
    genExpectationShown = true;
  } catch {
    throw new Error("cancelled");
  }
}

async function generatePointsForRequirement(row: Requirement) {
  if (row.stale || row.review_status === "needs_review" || generatingPointId.value !== null) return;
  await ensureGenerationExpectation().catch(() => null);
  if (!genExpectationShown) return;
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
        project_id: row.project_id ?? projectId.value ?? null,
        scope: "test_point",
        job_id: result.job_id,
        trigger: "auto",
      }).catch(() => {});
    }
    if (jobStatus === "partial_succeeded") {
      // R1 降级可见：LLM 失败但模板点有产出 → 明确部分完成与重试入口
      ElMessage.warning(
        `测试点生成部分完成：${jobError || "LLM 不可用/生成失败"}（仅模板测试点，可重新生成重试）——新增 ${
          stats.inserted || 0
        }，更新 ${stats.updated || 0}`,
      );
    } else {
      ElMessage.success(`已生成测试点：新增 ${stats.inserted || 0}，更新 ${stats.updated || 0}`);
    }
    // 生成只写下游测试点，需求复核状态不变；刷新列表让「下游：测试点 N」立即反映结果
    await loadRequirements();
    // B2 覆盖规划：生成前缺口清单的生成后对照（仍有未解决缺口时提示，不阻断）
    const plan = stats.coverage_plan || {};
    const unresolved = plan.unresolved || [];
    if (unresolved.length) {
      const detail = unresolved
        .slice(0, 5)
        .map((item: any) => `规则「${item.rule_name}」缺维度：${(item.missing_dimensions || []).join("、")}`)
        .join("；");
      ElMessage.warning(`覆盖规划缺口未解决 ${unresolved.length} 项：${detail}`);
    }
    try {
      await ElMessageBox.confirm("测试点已生成，是否前往「测试点管理」查看？", "生成完成", {
        type: "success",
        confirmButtonText: "查看测试点",
        cancelButtonText: "留在本页",
      });
      router.push({
        path: "/testpoints",
        query: { project_id: row.project_id ?? undefined, requirement_id: row.id },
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

async function handleBulkResult(result: Record<string, any>, ids: number[]) {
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
        if (item.status === "stale") return `需求 #${item.requirement_id} 已失效，跳过`;
        if (item.status === "needs_review") return `需求 #${item.requirement_id} 待复核，已跳过`;
        if (item.status === "not_found") return `需求 #${item.requirement_id} 不存在`;
        if (item.status === "degraded") return `需求 #${item.requirement_id} LLM 降级（仅模板点，可重试）`;
        if (item.status === "llm_failed") return `需求 #${item.requirement_id} LLM 失败（无产出，可重试）`;
        return `需求 #${item.requirement_id} 失败：${item.message || "未知错误"}`;
      })
      .join("；");
    ElMessage.warning(detail);
  }
  selection.value = [];
  if (succeeded > 0) {
    // 生成只写下游测试点，需求复核状态不变；刷新列表让「下游：测试点 N」立即反映结果
    await loadRequirements();
    try {
      await ElMessageBox.confirm("测试点已生成，是否前往「测试点管理」查看？", "生成完成", {
        type: "success",
        confirmButtonText: "查看测试点",
        cancelButtonText: "留在本页",
      });
      router.push({
        path: "/testpoints",
        query: { project_id: projectId.value ?? undefined, requirement_ids: ids.join(",") },
      });
    } catch {
      /* 留在本页 */
    }
  }
}

async function bulkGeneratePoints() {
  if (selection.value.length === 0) return;
  if (selection.value.length > BULK_POINTS_LIMIT) {
    ElMessage.warning(`一次最多生成 ${BULK_POINTS_LIMIT} 个需求的测试点，请减少选择（当前已选 ${selection.value.length} 条）`);
    return;
  }
  const pendingSelected = selection.value.filter((item) => item.review_status === "needs_review");
  if (pendingSelected.length > 0) {
    ElMessage.warning(
      `所选 ${pendingSelected.length} 个需求处于「待复核」，后端会跳过；请先复核通过后再生成测试点`,
    );
  }
  await ensureGenerationExpectation().catch(() => null);
  if (!genExpectationShown) return;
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
  const ids = selection.value.map((item) => item.id);
  bulkGeneratingPoints.value = true;
  try {
    // 后台生成（wait:false）：批量最多 5 个需求、每需求一次 LLM 调用，同步会超前端超时
    const fired = await generateBulkTestpoints(ids, false, false);
    if (!fired.job_id) {
      await handleBulkResult(fired, ids);
      return;
    }
    const polled = await pollTestpointJob(fired.job_id);
    // P0 质量校验自动触发：批量测试点生成完成后执行一次测试点校验（幂等）
    runQualityCheck({
      project_id: projectId.value || null,
      scope: "test_point",
      job_id: fired.job_id,
      trigger: "auto",
    }).catch(() => {});
    await handleBulkResult({ ...(polled.stats || {}), status: polled.status, error: polled.error }, ids);
  } catch (error: any) {
    ElMessage.error(error?.message || "批量生成失败");
  } finally {
    bulkGeneratingPoints.value = false;
  }
}

const detail = ref<{ requirement: Requirement; rules: any[]; evidence: any[]; clarifications: any[] } | null>(null);
const editForm = ref({ title: "", module_name: "", priority: "P2", description: "" });

async function loadProjects() {
  const page = await listProjects({ page: 1, size: 500 });
  projects.value = page.items;
  const queryProjectId = route.query.project_id;
  if (queryProjectId !== undefined) {
    const value = Number(queryProjectId);
    projectId.value = value === 0 ? 0 : page.items.some((item) => item.id === value) ? value : page.items[0]?.id || null;
  } else {
    projectId.value = page.items[0]?.id || null;
  }
}

async function loadDocuments() {
  if (!projectId.value) {
    documents.value = [];
    documentId.value = null;
    return;
  }
  try {
    documents.value = await listProjectDocuments(projectId.value);
  } catch {
    documents.value = [];
    return;
  }
  const queryDocumentId = route.query.document_id;
  const target = queryDocumentId !== undefined ? Number(queryDocumentId) : null;
  documentId.value = target && documents.value.some((item) => item.id === target) ? target : null;
}

// 列表请求序号：并发请求乱序返回时丢弃过期响应，避免旧结果覆盖新结果
let requirementsReqSeq = 0;

/** docs/17 体验优化 B：默认减负视图——一键切换「仅看待复核 / 全部」 */
function togglePendingOnly() {
  reviewStatus.value = reviewStatus.value === "needs_review" ? "" : "needs_review";
  if (reviewStatus.value !== "needs_review") {
    reasoningFilter.value = ""; // 退出待复核视图时清空子队列
  }
}

async function loadRequirements() {
  const seq = ++requirementsReqSeq;
  loading.value = true;
  try {
    const page = await listRequirements({
      project_id: projectId.value === 0 ? undefined : projectId.value || undefined,
      document_id: documentId.value || undefined,
      review_status: reviewStatus.value || undefined,
      reasoning_type: reviewStatus.value === "needs_review" ? reasoningFilter.value || undefined : undefined,
      stale: staleFilter.value === null ? undefined : staleFilter.value === 1,
      page: requirementPage.value,
      size: requirementPageSize.value,
    });
    if (seq !== requirementsReqSeq) {
      return;
    }
    requirements.value = page.items;
    requirementTotal.value = page.total;
  } catch {
    /* 已由全局 axios 拦截器提示 */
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
  if (!documentId.value) {
    interruptedJob.value = null;
    return;
  }
  try {
    const status = await getAnalyzeStatus(documentId.value);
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
  } catch {
    interruptedJob.value = null;
  }
}

async function resumeAnalysis() {
  if (!documentId.value) return;
  analyzing.value = true;
  try {
    const result = await analyzeDocument(documentId.value, false, false, false, true, false);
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
    analyzing.value = false;
  }
}

async function restartAnalysis() {
  if (!documentId.value) return;
  try {
    await ElMessageBox.confirm("将放弃已完成的断点结果并从头重新分析，继续吗？", "重新分析", {
      type: "warning",
      confirmButtonText: "重新分析",
      cancelButtonText: "取消",
    });
  } catch {
    return;
  }
  analyzing.value = true;
  try {
    const result = await analyzeDocument(documentId.value, false, false, false, false, true);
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
    analyzing.value = false;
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
  stopPolling();
  startClock();
  let consecutiveFailures = 0;
  let inFlight = false;
  pollTimer = window.setInterval(async () => {
    if (!jobId.value || inFlight) return;
    inFlight = true;
    try {
      const job = await getJob(jobId.value);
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
      if (job.status === "succeeded" || job.status === "partial_succeeded" || job.status === "failed") {
        stopPolling();
        analyzing.value = false;
        const failedChunks: any[] = result.failed_chunks || [];
        const qualityWarnings: any[] = result.quality_warnings || [];
        if (job.status === "failed") {
          ElMessage.error(`分析失败：${job.error || result.last_error || "未知错误"}`);
          analyzeMessage.value = `分析失败：${job.error || result.last_error || "未知错误"}`;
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
            `分析完成：新增 ${result.requirements_inserted || 0}，更新 ${result.requirements_updated || 0}`,
            `成功 ${result.chunks_succeeded ?? result.chunks_total ?? 0}/${result.chunks_total ?? 0} 块`,
            `待复核 ${result.needs_review || 0}`,
          ];
          if (qualityWarnings.length) {
            parts.push(`质量提示 ${qualityWarnings.length} 条`);
            ElMessage.warning(qualityWarnings[0].message || "拆解质量有提示，请查看");
          }
          analyzeMessage.value = parts.join("，");
          if (result.errors_count) ElMessage.warning(result.last_error || "");
        }
        await loadRequirements();
        // P0 质量校验自动触发：需求分析任务完成后执行一次需求校验（幂等：同 job 只留一条记录）
        runQualityCheck({
          project_id: projectId.value || null,
          scope: "requirement",
          job_id: jobId.value,
          trigger: "auto",
        }).catch(() => {});
      }
    } catch {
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
  // analyzing 前置：preview/confirm 的 await 之前就置位，双击不会发出两次请求
  if (analyzing.value) return;
  analyzing.value = true;
  let pollingStarted = false;
  try {
    if (!documentId.value) {
      ElMessage.warning("请先选择文档");
      return;
    }
    let totalHint = 0;
    if (!retryFailed) {
      const preview = await previewAnalysis(documentId.value);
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
    analyzeMessage.value = "";
    resetJob(true, totalHint);
    const result = await analyzeDocument(documentId.value, false, false, retryFailed);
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
    jobStatus.value = "failed";
  } finally {
    // 未进入轮询的所有路径（含确认框取消、预览失败）在此复位；
    // 进入轮询后由 startPolling 的回调负责复位 analyzing。
    // 注意：不能用 jobId 判断——jobId 在任务结束后仍保留，一旦提前退出会把 analyzing 永久锁死。
    if (!pollingStarted) {
      analyzing.value = false;
    }
  }
}

async function openDetail(row: Requirement) {
  const data = await getRequirement(row.id);
  detail.value = data;
  editForm.value = {
    title: data.requirement.title,
    module_name: data.requirement.module_name,
    priority: data.requirement.priority,
    description: data.requirement.description,
  };
  detailVisible.value = true;
}

async function saveEdit() {
  if (!detail.value) return;
  try {
    await updateRequirement(detail.value.requirement.id, {
      ...editForm.value,
      reviewer: "ui",
      reason: "manual edit",
    });
    ElMessage.success("已保存");
    await openDetail({ ...detail.value.requirement, ...editForm.value } as Requirement);
    await loadRequirements();
  } catch {
    /* 已由全局拦截器提示 */
  }
}

async function review(row: Requirement, action: "approve" | "reject") {
  const label = action === "approve" ? "通过" : "驳回";
  const lockedNote = action === "approve" ? "通过后会被锁定，重新分析不会覆盖。" : "驳回后不会被重新生成覆盖。";
  try {
    await ElMessageBox.confirm(`确认${label}需求 #${row.id}「${row.title}」？${lockedNote}`, `复核需求 #${row.id}`, {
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
    await bulkReviewRequirements({ ids: [row.id], action, reviewer: "ui", reason: action });
    ElMessage.success(action === "approve" ? "已通过" : "已驳回");
    await loadRequirements();
  } catch {
    /* 已由全局拦截器提示 */
  } finally {
    rowReviewingId.value = null;
  }
}

async function bulkReview(action: "approve" | "reject") {
  if (selection.value.length === 0) return;
  try {
    const ids = selection.value.map((item) => item.id);
    // 先预演：看清影响面（尤其有多少条处于待复核/已失效）再盖章
    const preview: any = await bulkReviewRequirements({
      ids,
      action,
      reviewer: "ui",
      reason: action,
      dry_run: true,
    });
    const pending = Number(preview?.needs_review || 0);
    const stale = Number(preview?.stale || 0);
    const parts = [`${action === "approve" ? "通过" : "驳回"} ${preview?.affected ?? ids.length} 条`];
    if (pending > 0) parts.push(`其中 ${pending} 条处于「待复核」`);
    if (stale > 0) parts.push(`${stale} 条已失效`);
    if (action === "approve" && pending > 0) {
      parts.push("通过后会被锁定，重新生成不再覆盖");
    }
    try {
      await ElMessageBox.confirm(`${parts.join("，")}。确认继续？`, "批量复核确认", {
        type: "warning",
        confirmButtonText: "确认",
        cancelButtonText: "取消",
      });
    } catch {
      return;
    }
    await bulkReviewRequirements({ ids, action, reviewer: "ui", reason: action });
    ElMessage.success(`${action === "approve" ? "已通过" : "已驳回"} ${ids.length} 条`);
    selection.value = [];
    await loadRequirements();
  } catch {
    /* 已由全局拦截器提示 */
  }
}

async function bulkRemove() {
  if (selection.value.length === 0) return;
  try {
    const ids = selection.value.map((item) => item.id);
    const preview = await bulkDeleteRequirements(ids, false);
    const affected = preview.affected || {};
    try {
      await ElMessageBox.confirm(
        `将删除 ${affected.requirements_removed ?? ids.length} 条需求，影响测试点 ${affected.testpoints_removed ?? 0}、用例 ${affected.cases_removed ?? 0}（整链软删除）。确认？`,
        "批量删除确认",
        { type: "warning", confirmButtonText: "删除", cancelButtonText: "取消" },
      );
    } catch {
      return;
    }
    await bulkDeleteRequirements(ids, true);
    ElMessage.success("已删除");
    selection.value = [];
    await loadRequirements();
  } catch {
    /* 已由全局拦截器提示 */
  }
}

async function remove(row: Requirement) {
  let affected: Record<string, number> = {};
  try {
    const preview = await deleteRequirement(row.id, false);
    affected = (preview.affected as Record<string, number>) || {};
  } catch {
    return;
  }
  const detail =
    `将删除需求「${row.title}」，同时整链软删除其测试点 ${affected.testpoints ?? 0} 条、用例 ${affected.cases ?? 0} 条` +
    "（含已复核资产，行数据不物理删除）。确认？";
  try {
    await ElMessageBox.confirm(detail, "删除确认", { type: "warning", confirmButtonText: "删除", cancelButtonText: "取消" });
  } catch {
    return;
  }
  try {
    await deleteRequirement(row.id, true);
    ElMessage.success("已删除");
    await loadRequirements();
  } catch {
    /* 已由全局拦截器提示 */
  }
}

async function resolve(row: any, status: "resolved" | "closed" | "open") {
  try {
    await updateClarification(row.id, status);
    ElMessage.success(status === "open" ? "已重新打开" : status === "closed" ? "已忽略" : "已标记为已解决");
    if (detail.value) {
      await openDetail(detail.value.requirement);
    }
    await loadRequirements();
  } catch {
    /* 已由全局拦截器提示 */
  }
}

const clarificationKindMap: Record<string, { label: string; type: string }> = {
  inconsistency: { label: "矛盾", type: "danger" },
  ambiguity: { label: "歧义", type: "warning" },
  infeasible: { label: "不可行", type: "danger" },
  incomplete: { label: "不完整", type: "warning" },
  duplicate: { label: "疑似重复", type: "info" },
  granularity: { label: "拆解粒度", type: "primary" },
  general: { label: "一般", type: "info" },
};

const clarificationStatusMap: Record<string, { label: string; type: string }> = {
  open: { label: "待处理", type: "warning" },
  resolved: { label: "已解决", type: "success" },
  closed: { label: "已忽略", type: "info" },
};

function clarificationLabel(kind: string): string {
  return clarificationKindMap[kind]?.label || kind || "一般";
}

function clarificationTagType(kind: string): string {
  return clarificationKindMap[kind]?.type || "info";
}

function clarificationStatusLabel(status: string): string {
  return clarificationStatusMap[status]?.label || status || "待处理";
}

function clarificationStatusTagType(status: string): string {
  return clarificationStatusMap[status]?.type || "info";
}

/** 合并目标用标题而不是裸 ID，用户才能确认要合并到哪一条 */
function targetRequirementTitle(row: any): string {
  const raw = (row.reason || "").slice("duplicate_of=".length);
  const targetId = Number(raw);
  if (!targetId) return raw || "目标需求";
  const found = requirements.value.find((item) => item.id === targetId);
  return found ? `「${found.title}」` : `需求 #${targetId}`;
}

/** B2 失效时间：后端 datetime 序列化为 ISO 串，展示为「YYYY-MM-DD HH:mm」。 */
function formatStaleAt(value: string | null | undefined): string {
  if (!value) return "";
  const raw = value.replace("T", " ").replace("Z", "");
  return raw.length >= 16 ? raw.slice(0, 16) : raw;
}

async function openDetailById(requirementId: number) {
  const data = await getRequirement(requirementId);
  await openDetail(data.requirement);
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
const credibilitySummary = computed(() => {
  const req = detail.value?.requirement;
  if (!req) return { type: "info", title: "", action: "" };
  const level = credibilityLevel(req);
  const rules = detail.value?.rules || [];
  const withEvidence = rules.filter((rule) => (rule.evidence || []).length > 0).length;
  const evidenceText = (detail.value?.evidence || []).length;
  const title = `可信度：${level.label} · 需求证据 ${evidenceText} 条 · 规则 ${withEvidence}/${rules.length} 有原文引文`;
  return { type: level.type, title, action: level.action };
});

/** docs/17 体验优化 D：详情快捷复核——通过并锁定 */
async function quickReview(action: "approve" | "reject") {
  if (!detail.value) return;
  const id = detail.value.requirement.id;
  const label = action === "approve" ? "通过" : "驳回";
  const lockedNote = action === "approve" ? "通过后将锁定，重新分析不会覆盖该需求。" : "";
  try {
    await ElMessageBox.confirm(`确认${label}该需求？${lockedNote}`, `复核需求 #${id}`, {
      type: action === "approve" ? "success" : "warning",
      confirmButtonText: `确认${label}`,
      cancelButtonText: "取消",
    });
  } catch {
    return;
  }
  await updateRequirement(id, { review_status: action === "approve" ? "approved" : "rejected", reviewer: "ui" });
  ElMessage.success(`已${label}需求 #${id}`);
  await openNextPendingRequirement(id);
}

/** docs/17 体验优化 D：连续复核流——审完自动跳本页下一条待复核 */
async function openNextPendingRequirement(currentId: number) {
  await loadRequirements();
  const next = requirements.value.find(
    (item) => item.id !== currentId && item.review_status === "needs_review",
  );
  if (next) {
    await openDetail(next);
    return;
  }
  detailVisible.value = false;
  ElMessage.info("本页待复核需求已处理完；点击刷新查看其余待复核（如有）");
}

watch(projectId, async () => {
  requirementPage.value = 1;
  await loadDocuments();
  await loadRequirements();
});
watch(documentId, () => {
  requirementPage.value = 1;
  loadRequirements();
  void loadAnalyzeStatus();
});
watch(reviewStatus, () => {
  requirementPage.value = 1;
  loadRequirements();
});
watch(staleFilter, () => {
  requirementPage.value = 1;
  loadRequirements();
});

watch([projectId, documentId, reviewStatus], () => {
  if (!hydrated.value) return;
  const query: Record<string, string> = {};
  if (projectId.value !== null) {
    query.project_id = String(projectId.value);
  }
  if (documentId.value) {
    query.document_id = String(documentId.value);
  }
  if (reviewStatus.value) {
    query.review_status = reviewStatus.value;
  }
  const current = route.query;
  const same =
    (current.project_id ?? undefined) === query.project_id &&
    (current.document_id ?? undefined) === query.document_id &&
    (current.review_status ?? undefined) === query.review_status;
  if (!same) {
    router.replace({ query });
  }
});

watch(
  () => route.query,
  () => {
    const q = route.query;
    let nextProject: number | null = null;
    if (q.project_id !== undefined) {
      const value = Number(q.project_id);
      nextProject = value === 0 ? 0 : projects.value.some((item) => item.id === value) ? value : projectId.value;
    }
    if (nextProject !== projectId.value) {
      projectId.value = nextProject;
    }
    const nextReviewStatus = typeof q.review_status === "string" ? q.review_status : "";
    if (nextReviewStatus !== reviewStatus.value) {
      reviewStatus.value = nextReviewStatus;
    }
    const nextDocument = q.document_id !== undefined ? Number(q.document_id) : null;
    if (nextDocument !== documentId.value && (nextDocument === null || documents.value.some((item) => item.id === nextDocument))) {
      documentId.value = nextDocument;
    }
  },
);

onMounted(async () => {
  // projectId 由 loadProjects 赋值会触发 watch(projectId) → loadDocuments + loadRequirements；
  // documentId 变更再触发 loadAnalyzeStatus。只在 projectId 未变化（无项目）时兜底加载，避免首屏双请求
  const before = projectId.value;
  await loadProjects();
  if (projectId.value === before) {
    await loadDocuments();
    await loadRequirements();
  }
  // hydration 完成后才允许 state→URL 回写，避免深链参数被默认值覆盖
  hydrated.value = true;
});

onUnmounted(() => {
  stopClock();
  stopPolling();
});
</script>

<style scoped>
.smooth-progress :deep(.el-progress-bar__inner) {
  transition: width 0.6s ease;
}

.downstream-link {
  font-size: 12px;
  vertical-align: baseline;
}
</style>
