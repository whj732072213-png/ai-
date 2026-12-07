<template>
  <div class="page">
    <el-tabs v-model="activeTab">
      <el-tab-pane label="评测概览" name="overview">
        <el-row :gutter="16">
          <el-col :span="6" v-for="card in overviewCards" :key="card.label">
            <el-card shadow="never">
              <el-statistic :title="card.label" :value="card.value" />
            </el-card>
          </el-col>
        </el-row>

        <el-card shadow="never" style="margin-top: 16px">
          <template #header>最近评测任务</template>
          <el-empty
            v-if="runs.length === 0"
            description="当前还没有评测记录。你可以选择一个项目中的测试用例生成批次，创建第一次 AI 质量评测。"
          >
            <el-button type="primary" @click="gotoCreateRun">创建第一次评测</el-button>
          </el-empty>
          <el-table v-else :data="runs" v-loading="loading" size="small" @row-click="(row: any) => openRun(row)">
            <el-table-column prop="id" label="ID" width="60" />
            <el-table-column prop="name" label="任务名称" min-width="180" show-overflow-tooltip />
            <el-table-column label="状态" width="110">
              <template #default="{ row }">
                <el-tag size="small" :type="statusTagType(row.status)">{{ statusLabel(row.status) }}</el-tag>
              </template>
            </el-table-column>
            <el-table-column prop="total_samples" label="样本数" width="80" />
            <el-table-column label="进度" width="150">
              <template #default="{ row }">
                <el-progress :percentage="row.progress ?? 0" :status="row.status === 'failed' ? 'exception' : undefined" />
              </template>
            </el-table-column>
            <el-table-column label="操作" width="120">
              <template #default="{ row }">
                <el-button link type="primary" @click.stop="openRun(row)">查看</el-button>
              </template>
            </el-table-column>
          </el-table>
        </el-card>

        <el-card shadow="never" style="margin-top: 16px">
          <template #header>本版本评测说明</template>
          <div class="muted">
            评测<strong>功能用例</strong>（结构完整性、关联、预期可验证性、重复、追溯）与<strong>接口用例</strong>（契约一致性、请求完整性、关联、追溯）；
            支持<strong>人工金标数据集</strong>逐样本对照（漂移检测）与可选 <strong>LLM 评审</strong>（结论携带逐字原文依据，仅作复核建议、不自动批准）。
            评测是<strong>只读</strong>的，不会修改正式用例；分数不可计算时显示「未计算/无基准」，不默认给 0 分或 100 分。
          </div>
        </el-card>
      </el-tab-pane>

      <el-tab-pane label="评测任务" name="tasks">
        <div class="toolbar">
          <el-select v-model="projectId" placeholder="选择项目" style="width: 220px">
            <el-option v-for="item in projects" :key="item.id" :label="item.name" :value="item.id" />
          </el-select>
          <el-button type="primary" @click="openCreate">创建评测任务</el-button>
          <el-button @click="loadRuns">刷新</el-button>
        </div>
        <el-table :data="runs" v-loading="loading" size="small">
          <el-table-column prop="id" label="ID" width="60" />
          <el-table-column prop="name" label="任务名称" min-width="180" show-overflow-tooltip />
          <el-table-column label="来源" width="150">
            <template #default="{ row }">{{ sourceLabel(row.source_type) }}</template>
          </el-table-column>
          <el-table-column label="状态" width="110">
            <template #default="{ row }">
              <el-tag size="small" :type="statusTagType(row.status)">{{ statusLabel(row.status) }}</el-tag>
            </template>
          </el-table-column>
          <el-table-column prop="total_samples" label="样本数" width="80" />
          <el-table-column prop="failed_samples" label="失败" width="70" />
          <el-table-column label="进度" width="110">
            <template #default="{ row }">{{ row.progress ?? 0 }}%</template>
          </el-table-column>
          <el-table-column label="创建时间" width="170">
            <template #default="{ row }">{{ formatDateTime(row.created_at) }}</template>
          </el-table-column>
          <el-table-column label="操作" width="200">
            <template #default="{ row }">
              <el-button
                v-if="row.status === 'pending'"
                link
                type="primary"
                :loading="executingId === row.id"
                :disabled="executingId !== null && executingId !== row.id"
                @click="execute(row)"
              >
                执行评测
              </el-button>
              <!-- A5：「查看报告」「详情」合并为单一入口（均调 openRun） -->
              <el-button v-if="row.status === 'completed'" link type="primary" @click="openRun(row)">查看报告</el-button>
            </template>
          </el-table-column>
        </el-table>
        <el-pagination
          v-model:current-page="runsPage"
          v-model:page-size="runsSize"
          :total="runsListTotal"
          :page-sizes="[20, 50, 100]"
          layout="total, sizes, prev, pager, next"
          size="small"
          style="margin-top: 8px; justify-content: flex-end"
          @current-change="loadRuns"
          @size-change="loadRuns"
        />
      </el-tab-pane>

      <el-tab-pane label="金标数据集" name="datasets">
        <div class="toolbar">
          <el-select v-model="datasetProjectId" placeholder="选择项目" style="width: 220px" @change="loadDatasets">
            <el-option v-for="item in projects" :key="item.id" :label="item.name" :value="item.id" />
          </el-select>
          <el-button type="primary" @click="openCreateDataset">创建金标数据集</el-button>
          <el-button @click="loadDatasets">刷新</el-button>
        </div>
        <el-table :data="datasets" v-loading="datasetsLoading" size="small">
          <el-table-column prop="id" label="ID" width="60" />
          <el-table-column prop="name" label="名称" min-width="180" show-overflow-tooltip />
          <el-table-column label="类型" width="90">
            <template #default="{ row }">{{ targetTypeLabel(row.target_type) }}</template>
          </el-table-column>
          <el-table-column prop="sample_count" label="样本数" width="80" />
          <el-table-column label="操作" width="90">
            <template #default="{ row }">
              <el-button link type="primary" @click="openDataset(row)">查看</el-button>
            </template>
          </el-table-column>
          <template #empty>
            <el-empty
              description="暂无金标数据集：点右上角「创建金标数据集」，将已通过用例存为参考快照"
              :image-size="70"
            />
          </template>
        </el-table>
        <div class="muted" style="margin-top: 8px; line-height: 1.6">
          金标数据集 = 人工审核通过用例的参考快照（保留证据、规则关联、断言）。创建后可在「创建评测任务」中以「金标数据集」为来源，
          对后续重新生成的用例做逐样本对照（标题/步骤/预期/断言漂移检测），并可开启 LLM 评审。
        </div>
      </el-tab-pane>

      <el-tab-pane label="评测报告" name="report" :disabled="!currentRun">
        <template v-if="currentRun">
          <el-descriptions :column="3" border size="small" style="margin-bottom: 12px">
            <el-descriptions-item label="任务">{{ currentRun.name }}</el-descriptions-item>
            <el-descriptions-item label="状态">{{ statusLabel(currentRun.status) }}</el-descriptions-item>
            <el-descriptions-item label="样本">{{ currentRun.total_samples }}</el-descriptions-item>
            <el-descriptions-item label="失败">{{ currentRun.failed_samples }}</el-descriptions-item>
            <el-descriptions-item label="跳过">{{ currentRun.skipped_samples }}</el-descriptions-item>
            <el-descriptions-item label="错误">{{ currentRun.error_message || "无" }}</el-descriptions-item>
          </el-descriptions>

          <h4>指标明细（分子/分母/口径）</h4>
          <el-table :data="metricRows" size="small">
            <el-table-column prop="label" label="指标" width="180" />
            <el-table-column prop="numerator" label="通过/命中" width="100" />
            <el-table-column prop="denominator" label="参与样本" width="100" />
            <el-table-column label="结果" min-width="160">
              <template #default="{ row }">{{ row.text }}</template>
            </el-table-column>
          </el-table>

          <h4 style="margin-top: 16px">问题分布</h4>
          <el-empty v-if="issueRows.length === 0" description="无问题样本" :image-size="60" />
          <el-table v-else :data="issueRows" size="small">
            <el-table-column prop="code" label="问题类型" min-width="220" />
            <el-table-column prop="count" label="数量" width="90" />
          </el-table>

          <h4 style="margin-top: 16px">评审器校准（方案 29 阶段 3）</h4>
          <el-alert
            v-if="(currentRun as any).judge_calibration"
            :title="(currentRun as any).judge_calibration.note"
            :type="(currentRun as any).judge_calibration.calibrated ? 'success' : 'warning'"
            :closable="false"
            show-icon
          />

          <h4 style="margin-top: 16px">回归约束（方案 29 阶段 4）</h4>
          <el-descriptions v-if="(currentRun as any).regression_summary" :column="4" border size="small">
            <el-descriptions-item label="总数">{{ (currentRun as any).regression_summary.total }}</el-descriptions-item>
            <el-descriptions-item label="已确认">{{ (currentRun as any).regression_summary.confirmed }}</el-descriptions-item>
            <el-descriptions-item label="待确认">{{ (currentRun as any).regression_summary.draft }}</el-descriptions-item>
            <el-descriptions-item label="已忽略">{{ (currentRun as any).regression_summary.dismissed }}</el-descriptions-item>
          </el-descriptions>

          <h4 style="margin-top: 16px">样本结果</h4>
          <div class="toolbar">
            <el-select v-model="sampleFilter" placeholder="结果状态" clearable size="small" style="width: 160px">
              <el-option label="通过" value="passed" />
              <el-option label="待复核" value="needs_review" />
              <el-option label="失败" value="failed" />
              <el-option label="跳过" value="skipped" />
            </el-select>
            <el-button size="small" @click="loadSamples">刷新</el-button>
          </div>
          <el-table :data="samples" size="small">
            <el-table-column prop="id" label="ID" width="60" />
            <el-table-column label="用例标题" min-width="200" show-overflow-tooltip>
              <template #default="{ row }">{{ row.target_snapshot?.name || row.target_ref }}</template>
            </el-table-column>
            <el-table-column label="结果" width="100">
              <template #default="{ row }">
                <el-tag size="small" :type="sampleStatusType(row.overall_status)">{{ sampleStatusLabel(row.overall_status) }}</el-tag>
              </template>
            </el-table-column>
            <el-table-column label="问题" min-width="200">
              <template #default="{ row }">{{ (row.issue_codes || []).map(issueCodeLabel).join("、") || "-" }}</template>
            </el-table-column>
            <el-table-column label="复核" width="90">
              <template #default="{ row }">{{ humanReviewStatusLabel(row.human_review_status) }}</template>
            </el-table-column>
            <el-table-column label="操作" width="90">
              <template #default="{ row }">
                <el-button link type="primary" @click="openSample(row)">详情</el-button>
              </template>
            </el-table-column>
          </el-table>
          <el-pagination
            v-if="sampleTotal > sampleSize"
            v-model:current-page="samplePage"
            v-model:page-size="sampleSize"
            :total="sampleTotal"
            layout="prev, pager, next, total"
            style="margin-top: 8px; justify-content: flex-end"
            @current-change="loadSamples"
            @size-change="loadSamples"
          />
        </template>
      </el-tab-pane>

      <el-tab-pane label="抽样与回归" name="sampling">
        <div class="toolbar">
          <span class="muted">每周抽样（随机 2 + 风险 2 + 盲区 1，覆盖需求/测试点链）；抽检结论与耗时直接记录，不计入总分。</span>
          <el-button size="small" @click="loadSamplingPlan">刷新计划</el-button>
          <el-button size="small" type="primary" :loading="samplingCreating" @click="createSamplingRun">生成本周抽样任务</el-button>
        </div>
        <el-alert v-if="samplingNote" :title="samplingNote" type="info" :closable="false" show-icon style="margin-bottom: 8px" />
        <el-table :data="samplingItems" size="small">
          <el-table-column label="链路" width="90">
            <template #default="{ row }">{{ row.chain === "requirement" ? "需求" : "测试点" }}</template>
          </el-table-column>
          <el-table-column label="标题" min-width="220" show-overflow-tooltip>
            <template #default="{ row }">{{ row.title }}</template>
          </el-table-column>
          <el-table-column label="抽样类型" width="100">
            <template #default="{ row }">{{ samplingKindLabel(row.sample_kind) }}</template>
          </el-table-column>
          <el-table-column label="说明" min-width="220">
            <template #default="{ row }">{{ row.blind ? "盲区样本：请先读原文，再看 AI 产出" : "-" }}</template>
          </el-table-column>
        </el-table>

        <h4 style="margin-top: 16px">抽样任务与抽检（每周 ≤5 份，单份约 2 分钟）</h4>
        <div class="toolbar">
          <el-select v-model="samplingRunId" placeholder="选择抽样任务" size="small" style="width: 320px" @change="loadSamplingSamples">
            <el-option v-for="item in samplingRuns" :key="item.id" :label="`${item.name}（${item.total_samples} 条）`" :value="item.id" />
          </el-select>
          <el-button size="small" @click="loadSamplingRuns">刷新任务</el-button>
        </div>
        <el-table :data="samplingSamples" size="small">
          <el-table-column label="样本" min-width="200" show-overflow-tooltip>
            <template #default="{ row }">{{ row.target_snapshot?.title || row.target_ref }}</template>
          </el-table-column>
          <el-table-column label="自动检查" width="110">
            <template #default="{ row }">
              <el-tag size="small" :type="sampleStatusType(row.overall_status)">{{ sampleStatusLabel(row.overall_status) }}</el-tag>
            </template>
          </el-table-column>
          <el-table-column label="结论" width="150">
            <template #default="{ row }">
              <el-select v-model="reviewDraft[row.id].status" size="small" style="width: 130px">
                <el-option label="可直接采用" value="approved" />
                <el-option label="小改可用" value="misreport" />
                <el-option label="需实质返工" value="missed_report" />
                <el-option label="争议/无法判断" value="needs_info" />
              </el-select>
            </template>
          </el-table-column>
          <el-table-column label="耗时(分钟)" width="120">
            <template #default="{ row }">
              <el-input-number v-model="reviewDraft[row.id].duration" :min="0" size="small" style="width: 100px" />
            </template>
          </el-table-column>
          <el-table-column label="备注" width="170">
            <template #default="{ row }"><el-input v-model="reviewDraft[row.id].note" size="small" /></template>
          </el-table-column>
          <el-table-column label="操作" width="90">
            <template #default="{ row }">
              <el-button link type="primary" @click="submitSampleReview(row)">保存</el-button>
            </template>
          </el-table-column>
        </el-table>

        <h4 style="margin-top: 16px">缺陷回灌（回归约束：短约束，不复制标准答案）</h4>
        <div class="toolbar">
          <el-select v-model="regressionForm.chain" size="small" style="width: 110px">
            <el-option label="需求链" value="requirement" />
            <el-option label="测试点链" value="testpoint" />
          </el-select>
          <el-select v-model="regressionForm.kind" size="small" style="width: 170px">
            <el-option label="应包含(must_include)" value="must_include" />
            <el-option label="不得包含(must_not)" value="must_not" />
            <el-option label="须可追溯" value="must_be_traceable" />
            <el-option label="须可测试" value="must_be_testable" />
          </el-select>
          <el-input v-model="regressionForm.note" size="small" placeholder="短约束，例如：不得把未提及的支付方式当需求" style="width: 360px" />
          <el-button size="small" type="primary" @click="createRegression">回灌</el-button>
          <el-button size="small" @click="checkRegressions">执行命中检查</el-button>
        </div>
        <el-table :data="regressions" size="small">
          <el-table-column label="链路" width="90">
            <template #default="{ row }">{{ row.chain === "requirement" ? "需求" : "测试点" }}</template>
          </el-table-column>
          <el-table-column prop="kind" label="类型" width="150" />
          <el-table-column prop="note" label="约束" min-width="240" show-overflow-tooltip />
          <el-table-column prop="status" label="状态" width="90" />
          <el-table-column label="最近检查" width="100">
            <template #default="{ row }">{{ row.last_check_status }}</template>
          </el-table-column>
          <el-table-column label="操作" width="150">
            <template #default="{ row }">
              <el-button link type="primary" size="small" @click="setRegressionStatus(row, 'confirmed')">确认</el-button>
              <el-button link type="warning" size="small" @click="setRegressionStatus(row, 'dismissed')">忽略</el-button>
            </template>
          </el-table-column>
        </el-table>
      </el-tab-pane>
    </el-tabs>

    <el-dialog v-model="createVisible" title="创建评测任务" width="620px">
      <el-form :model="createForm" label-width="110px">
        <el-form-item label="项目" required>
          <el-select v-model="createForm.project_id" style="width: 100%">
            <el-option v-for="item in projects" :key="item.id" :label="item.name" :value="item.id" />
          </el-select>
        </el-form-item>
        <el-form-item label="评测对象" required>
          <el-radio-group v-model="createForm.target_type">
            <el-radio value="functional_testcase">功能用例</el-radio>
            <el-radio value="api_testcase">接口用例</el-radio>
            <el-radio value="requirement">需求分析</el-radio>
            <el-radio value="testpoint">需求测试点</el-radio>
          </el-radio-group>
        </el-form-item>
        <el-form-item label="评测来源" required>
          <el-radio-group v-model="createForm.source_type">
            <template v-if="createForm.target_type === 'requirement'">
              <el-radio value="document">按文档</el-radio>
              <el-radio value="manual_selection">手动选择需求</el-radio>
            </template>
            <template v-else-if="createForm.target_type === 'testpoint'">
              <el-radio value="requirement">按需求</el-radio>
              <el-radio value="document">按文档</el-radio>
              <el-radio value="generation_batch">生成批次</el-radio>
              <el-radio value="manual_selection">手动选择测试点</el-radio>
            </template>
            <template v-else>
              <el-radio value="generation_batch" :disabled="createForm.target_type === 'api_testcase'">生成批次</el-radio>
              <el-radio value="requirement">按需求</el-radio>
              <el-radio value="manual_selection">手动选择用例</el-radio>
              <el-radio value="dataset">金标数据集</el-radio>
            </template>
          </el-radio-group>
        </el-form-item>
        <el-form-item v-if="createForm.source_type === 'document' && ['requirement', 'testpoint'].includes(createForm.target_type)" label="文档">
          <el-select v-model="createForm.source_ref" placeholder="选择文档" clearable style="width: 100%">
            <el-option v-for="item in documents" :key="item.id" :label="item.name" :value="`doc:${item.id}`" />
          </el-select>
        </el-form-item>
        <el-form-item v-if="createForm.source_type === 'generation_batch'" label="生成批次">
          <el-select v-model="createForm.batch_id" placeholder="选择生成批次" clearable style="width: 100%">
            <el-option v-for="item in batches" :key="item.id" :label="`批次 #${item.id} · ${item.sample_count} 条`" :value="item.id" />
          </el-select>
          <div v-if="batches.length === 0" class="muted" style="width: 100%; line-height: 1.6">
            该项目暂无功能用例生成批次（历史用例可能未关联批次），可改用「按需求」或「手动选择用例」。
          </div>
        </el-form-item>
        <el-form-item v-if="createForm.source_type === 'requirement'" label="需求">
          <el-select v-model="createForm.source_ref" placeholder="选择需求" clearable style="width: 100%">
            <el-option v-for="item in requirements" :key="item.id" :label="item.title" :value="`requirement:${item.id}`" />
          </el-select>
        </el-form-item>
        <el-form-item v-if="createForm.source_type === 'manual_selection'" :label="createForm.target_type === 'requirement' ? '选择需求' : createForm.target_type === 'testpoint' ? '选择测试点' : '选择用例'">
          <el-select
            v-model="createForm.case_ids"
            multiple
            filterable
            style="width: 100%"
            :placeholder="`仅显示未删除、未失效的${
              createForm.target_type === 'api_testcase' ? '接口' : createForm.target_type === 'functional_testcase' ? '功能' : createForm.target_type === 'requirement' ? '需求' : '测试点'
            }`"
          >
            <el-option v-for="item in caseOptions" :key="item.id" :label="item.label" :value="item.id" />
          </el-select>
        </el-form-item>
        <el-form-item v-if="createForm.source_type === 'dataset'" label="金标数据集">
          <el-select v-model="createForm.dataset_id" placeholder="选择人工金标数据集" style="width: 100%">
            <el-option
              v-for="item in datasetRunOptions"
              :key="item.id"
              :label="`${item.name}（${item.target_type === 'api_testcase' ? '接口' : '功能'}）`"
              :value="item.id"
            />
          </el-select>
          <div v-if="datasetRunOptions.length === 0" class="muted" style="width: 100%; line-height: 1.6">
            暂无匹配当前项目与评测类型的金标数据集。可先在「测试用例管理」页把人工审核通过的用例导出为金标：手动选择用例创建数据集（另见使用说明 §8.2）。
          </div>
        </el-form-item>
        <el-form-item label="评测指标">
          <el-checkbox-group v-model="createForm.metrics_list">
            <template v-if="createForm.target_type === 'functional_testcase'">
              <el-checkbox value="structure_completeness">结构完整性</el-checkbox>
              <el-checkbox value="association">需求/测试点关联</el-checkbox>
              <el-checkbox value="expected_verifiability">预期结果可验证</el-checkbox>
              <el-checkbox value="duplicate_detection">重复用例</el-checkbox>
              <el-checkbox value="traceability">需求追溯</el-checkbox>
              <el-checkbox v-if="createForm.source_type === 'dataset'" value="reference_match">金标对照</el-checkbox>
            </template>
            <template v-else-if="createForm.target_type === 'api_testcase'">
              <el-checkbox value="contract_conformance">接口契约一致性</el-checkbox>
              <el-checkbox value="request_completeness">请求完整性</el-checkbox>
              <el-checkbox value="association">需求/测试点关联</el-checkbox>
              <el-checkbox value="traceability">需求追溯</el-checkbox>
              <el-checkbox v-if="createForm.source_type === 'dataset'" value="reference_match">金标对照</el-checkbox>
            </template>
            <template v-else-if="createForm.target_type === 'requirement'">
              <el-checkbox value="structure">结构完整（标题/描述）</el-checkbox>
              <el-checkbox value="evidence_traceable">证据可追溯（引文在原文中）</el-checkbox>
              <el-checkbox value="state_consistency">状态一致性（推断/信息不足须待复核）</el-checkbox>
              <el-checkbox value="duplicate">重复候选</el-checkbox>
            </template>
            <template v-else>
              <el-checkbox value="structure">结构完整（标题）</el-checkbox>
              <el-checkbox value="association">需求/规则关联有效</el-checkbox>
              <el-checkbox value="expected_verifiable">预期可判定</el-checkbox>
              <el-checkbox value="duplicate">重复候选</el-checkbox>
            </template>
          </el-checkbox-group>
        </el-form-item>
        <el-form-item v-if="!['requirement', 'testpoint'].includes(createForm.target_type)" label="LLM 评审">
          <el-switch v-model="createForm.judge_enabled" />
          <div class="muted" style="margin-left: 8px; line-height: 1.6">
            开启后调用大模型对比目标与金标，结论仅作<strong>复核建议</strong>（必须携带逐字原文依据），不自动批准任何用例；需真实 LLM 调用。
          </div>
        </el-form-item>
        <el-form-item label="任务名称">
          <el-input v-model="createForm.name" placeholder="留空自动生成" />
        </el-form-item>
      </el-form>
      <el-alert type="info" :closable="false" show-icon style="margin-bottom: 8px">
        规则评测不调用大模型、不产生费用；评测仅读取样本，不会修改正式用例；结果保存在本地数据库。
      </el-alert>
      <template #footer>
        <el-button @click="createVisible = false">取消</el-button>
        <el-button type="primary" :loading="creating" @click="submitCreate(true)">创建并执行</el-button>
        <el-button :loading="creating" @click="submitCreate(false)">仅创建</el-button>
      </template>
    </el-dialog>

    <el-drawer v-model="sampleVisible" title="样本详情" size="55%">
      <template v-if="currentSample">
        <el-descriptions :column="2" border size="small" style="margin-bottom: 12px">
          <el-descriptions-item label="用例标题" :span="2">{{ currentSample.target_snapshot?.name || "-" }}</el-descriptions-item>
          <el-descriptions-item label="结果" :span="2">{{ sampleStatusLabel(currentSample.overall_status) }}</el-descriptions-item>
          <el-descriptions-item label="步骤" :span="2">{{ (currentSample.target_snapshot?.steps || []).join(" → ") || "-" }}</el-descriptions-item>
          <el-descriptions-item label="预期结果" :span="2">{{ currentSample.target_snapshot?.expected_result || "-" }}</el-descriptions-item>
        </el-descriptions>
        <h4>规则结果</h4>
        <el-table :data="ruleRows" size="small">
          <el-table-column prop="label" label="指标" width="180" />
          <el-table-column label="结果" width="110">
            <template #default="{ row }">{{ sampleStatusLabel(row.status) }}</template>
          </el-table-column>
          <el-table-column prop="issues" label="问题" min-width="200" />
        </el-table>
        <template v-if="judgeFindings.length > 0">
          <h4 style="margin-top: 16px">LLM 复核建议（不自动批准，仅供人工参考）</h4>
          <el-table :data="judgeFindings" size="small">
            <el-table-column prop="severity" label="级别" width="80" />
            <el-table-column prop="issue" label="问题" min-width="200" />
            <el-table-column prop="quote" label="原文依据（逐字引用）" min-width="200" />
          </el-table>
        </template>
        <h4 style="margin-top: 16px">人工复核（仅修改评测记录，不改正式用例）</h4>
        <el-radio-group v-model="reviewForm.human_review_status" style="margin-bottom: 8px">
          <el-radio value="approved">认可结论</el-radio>
          <el-radio value="misreport">标记误报</el-radio>
          <el-radio value="missed_report">标记漏报</el-radio>
          <el-radio value="needs_info">需补充需求信息</el-radio>
        </el-radio-group>
        <el-input v-model="reviewForm.note" type="textarea" :rows="2" placeholder="备注（可选）" style="margin-bottom: 8px" />
        <el-button type="primary" size="small" @click="submitReview">保存复核</el-button>
      </template>
    </el-drawer>
    <el-dialog v-model="createDatasetVisible" title="创建金标数据集" width="560px">
      <el-form :model="datasetForm" label-width="110px">
        <el-form-item label="项目" required>
          <el-select v-model="datasetForm.project_id" style="width: 100%">
            <el-option v-for="item in projects" :key="item.id" :label="item.name" :value="item.id" />
          </el-select>
        </el-form-item>
        <el-form-item label="用例类型" required>
          <el-radio-group v-model="datasetForm.target_type">
            <el-radio value="functional_testcase">功能用例</el-radio>
            <el-radio value="api_testcase">接口用例</el-radio>
          </el-radio-group>
        </el-form-item>
        <el-form-item label="选择用例" required>
          <el-select v-model="datasetForm.case_ids" multiple filterable style="width: 100%" :placeholder="`选择已人工确认的${datasetForm.target_type === 'api_testcase' ? '接口' : '功能'}用例作为金标`">
            <el-option v-for="item in datasetCaseOptions" :key="item.id" :label="item.name" :value="item.id" />
          </el-select>
        </el-form-item>
        <el-form-item label="名称">
          <el-input v-model="datasetForm.name" placeholder="留空自动生成" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="createDatasetVisible = false">取消</el-button>
        <el-button type="primary" :loading="creatingDataset" @click="submitCreateDataset">创建</el-button>
      </template>
    </el-dialog>

    <el-drawer v-model="datasetVisible" title="金标数据集详情" size="55%">
      <template v-if="currentDataset">
        <el-descriptions :column="2" border size="small" style="margin-bottom: 12px">
          <el-descriptions-item label="名称" :span="2">{{ currentDataset.name }}</el-descriptions-item>
          <el-descriptions-item label="类型" :span="2">{{ currentDataset.target_type === "api_testcase" ? "接口用例" : "功能用例" }}</el-descriptions-item>
        </el-descriptions>
        <el-table :data="currentDataset.samples || []" size="small">
          <el-table-column prop="id" label="ID" width="60" />
          <el-table-column label="金标用例" min-width="220" show-overflow-tooltip>
            <template #default="{ row }">{{ row.reference_case_snapshot?.name || row.sample_key }}</template>
          </el-table-column>
          <el-table-column label="快照完整性" min-width="200">
            <template #default="{ row }">
              {{ row.reference_case_snapshot?.rule_refs?.length ? `规则关联 ${row.reference_case_snapshot.rule_refs.length} 条` : "无规则关联" }} ·
              {{ row.reference_case_snapshot?.evidence?.length ? `证据 ${row.reference_case_snapshot.evidence.length} 条` : "无证据" }}
            </template>
          </el-table-column>
        </el-table>
      </template>
    </el-drawer>
  </div>
</template>

<script setup lang="ts">
import { ElMessage } from "element-plus";
import { computed, onMounted, onUnmounted, ref, watch } from "vue";

import {
  checkRegressions as apiCheckRegressions,
  createEvaluationDataset,
  createEvaluationRun,
  createRegression as apiCreateRegression,
  createSamplingRun as apiCreateSamplingRun,
  evaluationOverview,
  executeEvaluationRun,
  getEvaluationDataset,
  getEvaluationReport,
  getEvaluationRun,
  getSamplingPlan,
  listEvaluationBatches,
  listEvaluationDatasets,
  listEvaluationRuns,
  listEvaluationSamples,
  listRegressions,
  patchRegression,
  reviewEvaluationSample,
  type EvaluationDataset,
  type EvaluationRunSummary,
  type EvaluationSample,
} from "@/api/evaluations";
import { listProjects, type Project } from "@/api/projects";
import { listProjectDocuments } from "@/api/documents";
import { listRequirements } from "@/api/requirements";
import { listTestcases } from "@/api/testcases";
import { listTestpoints } from "@/api/testpoints";
import { formatDateTime } from "@/utils/datetime";
import { humanReviewStatusLabel, issueCodeLabel } from "@/utils/labels";

const activeTab = ref("overview");

// ---------------- docs/plans/29 阶段 2/3/4：抽样复核与缺陷回灌 ----------------
const samplingItems = ref<any[]>([]);
const samplingNote = ref("");
const samplingRuns = ref<EvaluationRunSummary[]>([]);
const samplingRunId = ref<number | null>(null);
const samplingSamples = ref<EvaluationSample[]>([]);
const samplingCreating = ref(false);
const reviewDraft = ref<Record<number, { status: string; duration: number | null; note: string }>>({});
const regressions = ref<any[]>([]);
const regressionForm = ref({ chain: "requirement", kind: "must_include", note: "" });

function samplingKindLabel(kind: string): string {
  return kind === "random" ? "随机" : kind === "risk" ? "风险" : kind === "blind" ? "盲区" : "-";
}

async function loadSamplingPlan() {
  if (!projectId.value) return;
  try {
    const plan = await getSamplingPlan(projectId.value);
    samplingItems.value = plan.items || [];
    samplingNote.value = plan.note || "";
  } catch {
    /* 已由全局拦截器提示 */
  }
}

async function loadSamplingRuns() {
  if (!projectId.value) return;
  try {
    const page = await listEvaluationRuns({ project_id: projectId.value, page: 1, size: 50 });
    samplingRuns.value = (page.items || []).filter((item) => (item as any).source_type === "sampling");
    if (samplingRunId.value === null && samplingRuns.value.length) {
      samplingRunId.value = samplingRuns.value[0].id;
      void loadSamplingSamples();
    }
  } catch {
    /* 已由全局拦截器提示 */
  }
}

async function loadSamplingSamples() {
  if (!samplingRunId.value) {
    samplingSamples.value = [];
    return;
  }
  try {
    const page = await listEvaluationSamples(samplingRunId.value, { page: 1, size: 50 });
    samplingSamples.value = page.items || [];
    const draft: Record<number, { status: string; duration: number | null; note: string }> = {};
    for (const item of samplingSamples.value) {
      draft[item.id] = {
        status: item.human_review_status || "approved",
        duration: (item as any).human_review_minutes ?? null,
        note: item.human_review_note || "",
      };
    }
    reviewDraft.value = draft;
  } catch {
    /* 已由全局拦截器提示 */
  }
}

async function createSamplingRun() {
  if (!projectId.value) return;
  samplingCreating.value = true;
  try {
    const run = await apiCreateSamplingRun({ project_id: projectId.value });
    ElMessage.success(`本周抽样任务已生成：${run.total_samples} 条样本`);
    samplingRunId.value = run.id;
    await Promise.all([loadSamplingRuns(), loadSamplingSamples()]);
  } catch {
    /* 已由全局拦截器提示 */
  } finally {
    samplingCreating.value = false;
  }
}

async function submitSampleReview(row: EvaluationSample) {
  const draft = reviewDraft.value[row.id] || { status: "approved", duration: null, note: "" };
  try {
    await reviewEvaluationSample(samplingRunId.value as number, row.id, {
      human_review_status: draft.status,
      note: draft.note,
      duration_minutes: draft.duration ?? undefined,
    });
    ElMessage.success("抽检结论已保存");
    await loadSamplingRuns();
  } catch {
    /* 已由全局拦截器提示 */
  }
}

async function loadRegressions() {
  try {
    const data = await listRegressions(projectId.value || undefined);
    regressions.value = data.items || [];
  } catch {
    /* 已由全局拦截器提示 */
  }
}

async function createRegression() {
  if (!regressionForm.value.note.trim()) {
    ElMessage.warning("请填写短约束内容");
    return;
  }
  try {
    await apiCreateRegression({ ...regressionForm.value, project_id: projectId.value });
    ElMessage.success("已回灌为回归约束（待确认）");
    regressionForm.value.note = "";
    await loadRegressions();
  } catch {
    /* 已由全局拦截器提示 */
  }
}

async function setRegressionStatus(row: any, status: string) {
  try {
    await patchRegression(row.id, status);
    await loadRegressions();
  } catch {
    /* 已由全局拦截器提示 */
  }
}

async function checkRegressions() {
  try {
    const result = await apiCheckRegressions(projectId.value || undefined);
    ElMessage.success(`命中检查完成：检查 ${result.checked}，通过 ${result.passed}，失败 ${result.failed}`);
    await loadRegressions();
  } catch {
    /* 已由全局拦截器提示 */
  }
}
const projects = ref<Project[]>([]);
const projectId = ref<number | null>(null);
const requirements = ref<any[]>([]);
const functionalCases = ref<any[]>([]);
const apiCases = ref<any[]>([]);
const documents = ref<any[]>([]);
const testpoints = ref<any[]>([]);
const batches = ref<{ id: number; sample_count: number; started_at: string | null }[]>([]);
const runs = ref<EvaluationRunSummary[]>([]);
const loading = ref(false);
const creating = ref(false);
const executingId = ref<number | null>(null);
const runsPage = ref(1);
const runsSize = ref(20);
const runsListTotal = ref(0);
const createVisible = ref(false);
const currentRun = ref<EvaluationRunSummary | null>(null);
const samples = ref<EvaluationSample[]>([]);
const sampleFilter = ref("");
const samplePage = ref(1);
const sampleSize = ref(20);
const sampleTotal = ref(0);
const sampleVisible = ref(false);
const currentSample = ref<EvaluationSample | null>(null);
const reviewForm = ref({ human_review_status: "approved", note: "" });
const issueDistribution = ref<Record<string, number>>({});

const FUNCTIONAL_METRICS = ["structure_completeness", "association", "expected_verifiability", "duplicate_detection", "traceability"];
const API_METRICS = ["contract_conformance", "request_completeness", "association", "traceability"];
const REQUIREMENT_METRICS = ["structure", "evidence_traceable", "state_consistency", "duplicate"];
const TESTPOINT_METRICS = ["structure", "association", "expected_verifiable", "duplicate"];

function metricsFor(type: string): string[] {
  if (type === "api_testcase") return API_METRICS;
  if (type === "requirement") return REQUIREMENT_METRICS;
  if (type === "testpoint") return TESTPOINT_METRICS;
  return FUNCTIONAL_METRICS;
}

function targetTypeLabel(type: string): string {
  if (type === "api_testcase") return "接口用例";
  if (type === "requirement") return "需求分析";
  if (type === "testpoint") return "需求测试点";
  return "功能用例";
}

const createForm = ref<any>({
  project_id: null,
  target_type: "functional_testcase",
  source_type: "generation_batch",
  source_ref: "",
  batch_id: null,
  dataset_id: null,
  case_ids: [],
  metrics_list: [...FUNCTIONAL_METRICS],
  judge_enabled: false,
  name: "",
});

const overviewCards = computed(() => [
  { label: "累计评测任务", value: runs.value.length ? runsTotal.value : 0 },
  { label: "累计样本", value: totalSamples.value },
  { label: "最近任务状态", value: latestStatus.value },
]);
const runsTotal = ref(0);
const totalSamples = ref(0);
const latestStatus = ref("-");

const METRIC_LABELS: Record<string, string> = {
  structure_completeness: "结构完整率",
  association: "需求/测试点关联率",
  expected_verifiability: "预期结果可验证性",
  traceability: "需求追溯率",
  duplicate_detection: "重复用例率",
  contract_conformance: "接口契约一致率",
  request_completeness: "请求完整率",
  reference_match: "金标对照一致率",
  structure: "结构完整率",
  evidence_traceable: "证据可追溯率",
  state_consistency: "状态一致率",
  expected_verifiable: "预期可判定率",
  duplicate: "重复候选率",
};

function statusLabel(status: string): string {
  const map: Record<string, string> = { pending: "待执行", running: "执行中", completed: "已完成", failed: "失败" };
  return map[status] || status;
}
function statusTagType(status: string): string {
  const map: Record<string, string> = { pending: "info", running: "warning", completed: "success", failed: "danger" };
  return map[status] || "info";
}
function sourceLabel(source: string): string {
  const map: Record<string, string> = {
    generation_batch: "生成批次",
    requirement: "按需求",
    document: "按文档",
    manual_selection: "手动选择",
    dataset: "金标数据集",
    auto: "自动检查",
    sampling: "每周抽样",
  };
  return map[source] || source;
}
function sampleStatusLabel(status: string): string {
  const map: Record<string, string> = { passed: "通过", needs_review: "待复核", failed: "失败", skipped: "跳过" };
  return map[status] || status;
}
function sampleStatusType(status: string): string {
  const map: Record<string, string> = { passed: "success", needs_review: "warning", failed: "danger", skipped: "info" };
  return map[status] || "info";
}

const metricRows = computed(() => {
  const summary = currentRun.value?.metric_summary || {};
  const rows: any[] = [];
  for (const [code, label] of Object.entries(METRIC_LABELS)) {
    const item = summary[code];
    if (!item) continue;
    if (code === "expected_verifiability") {
      rows.push({
        label,
        numerator: item.passed_count ?? "-",
        denominator: item.denominator ?? "-",
        text: `明确通过 ${item.passed_count} · 可疑 ${item.vague_count} · 明确失败 ${item.failed_count}（值=${item.value ?? "未计算"}%）`,
      });
    } else {
      rows.push({
        label,
        numerator: item.numerator ?? "-",
        denominator: item.denominator ?? "-",
        text: item.value == null ? "无可评测样本" : `${item.value}%`,
      });
    }
  }
  return rows;
});

const issueRows = computed(() =>
  Object.entries(issueDistribution.value)
    .map(([code, count]) => ({ code: issueCodeLabel(code), count }))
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
      status: sampleStatusLabel(item.status),
      issues: (item.issues || []).map((issue: string) => issueCodeLabel(issue)).join("、") || "-",
    });
  }
  if (results.duplicate_candidate) {
    rows.push({ label: "重复用例", status: "重复候选", issues: "与同任务其他样本内容完全相同" });
  }
  return rows;
});

async function loadProjects() {
  const page = await listProjects({ page: 1, size: 500 });
  projects.value = page.items;
  projectId.value = page.items[0]?.id || null;
}

async function loadRuns() {
  loading.value = true;
  try {
    const page = await listEvaluationRuns({
      project_id: projectId.value || undefined,
      page: runsPage.value,
      size: runsSize.value,
    });
    runs.value = page.items;
    runsListTotal.value = page.total;
    const overview = await evaluationOverview(projectId.value || undefined);
    runsTotal.value = overview.total_runs;
    totalSamples.value = overview.total_samples;
    latestStatus.value = overview.latest_run ? statusLabel(overview.latest_run.status) : "-";
  } finally {
    loading.value = false;
  }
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
  pollFailures = 0;
  pollTimer = window.setInterval(async () => {
    if (pollInFlight) return;
    pollInFlight = true;
    try {
      const run = await getEvaluationRun(runId);
      pollFailures = 0;
      const index = runs.value.findIndex((item) => item.id === runId);
      if (index >= 0) {
        runs.value[index] = { ...runs.value[index], ...run };
      }
      if (run.status !== "running") {
        stopPolling();
        if (run.status === "completed") {
          ElMessage.success(`评测完成：${run.total_samples} 条样本，失败 ${run.failed_samples} 条`);
        } else if (run.status === "failed") {
          ElMessage.error(`评测失败：${run.error_message || "未知错误"}`);
        }
        await loadRuns();
      }
    } catch {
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

async function loadRequirements() {
  if (!createForm.value.project_id) {
    requirements.value = [];
    return;
  }
  const page = await listRequirements({ project_id: createForm.value.project_id, page: 1, size: 500 });
  requirements.value = page.items;
}

async function loadDocuments() {
  if (!createForm.value.project_id) {
    documents.value = [];
    return;
  }
  try {
    documents.value = await listProjectDocuments(createForm.value.project_id);
  } catch {
    documents.value = [];
  }
}

async function loadTestpoints() {
  if (!createForm.value.project_id) {
    testpoints.value = [];
    return;
  }
  try {
    const page = await listTestpoints({ project_id: createForm.value.project_id, page: 1, size: 500 });
    testpoints.value = page.items;
  } catch {
    testpoints.value = [];
  }
}

async function loadBatches() {
  if (!createForm.value.project_id) {
    batches.value = [];
    return;
  }
  batches.value = await listEvaluationBatches(createForm.value.project_id);
}

async function loadFunctionalCases() {  if (!createForm.value.project_id) {
    functionalCases.value = [];
    return;
  }
  const page = await listTestcases({ project_id: createForm.value.project_id, case_type: "functional", page: 1, size: 500 });
  functionalCases.value = page.items;
}

async function loadApiCases() {
  if (!createForm.value.project_id) {
    apiCases.value = [];
    return;
  }
  const page = await listTestcases({ project_id: createForm.value.project_id, case_type: "api", page: 1, size: 500 });
  apiCases.value = page.items;
}

const caseOptions = computed(() => {
  if (createForm.value.target_type === "api_testcase") return apiCases.value;
  if (createForm.value.target_type === "requirement")
    return requirements.value.map((item) => ({ ...item, label: item.title }));
  if (createForm.value.target_type === "testpoint")
    return testpoints.value.map((item) => ({ ...item, label: item.title }));
  return functionalCases.value;
});

async function loadDatasets() {
  if (!datasetProjectId.value) {
    datasets.value = [];
    return;
  }
  datasetsLoading.value = true;
  try {
    const page = await listEvaluationDatasets({ project_id: datasetProjectId.value });
    datasets.value = page.items as any[];
  } finally {
    datasetsLoading.value = false;
  }
}

function openCreate() {
  createForm.value = {
    project_id: projectId.value,
    target_type: "functional_testcase",
    source_type: "generation_batch",
    source_ref: "",
    batch_id: null,
    dataset_id: null,
    case_ids: [],
    metrics_list: [...FUNCTIONAL_METRICS],
    judge_enabled: false,
    name: "",
  };
  createVisible.value = true;
  datasetProjectId.value = createForm.value.project_id;
  loadBatches();
  loadRequirements();
  loadFunctionalCases();
  loadApiCases();
  loadDatasets();
}

watch(
  () => createForm.value.project_id,
  () => {
    if (!createVisible.value) return;
    // 换项目后旧选项全部作废：清空已选来源，并按新项目重载批次/需求/用例/金标数据集
    createForm.value.batch_id = null;
    createForm.value.source_ref = "";
    createForm.value.case_ids = [];
    createForm.value.dataset_id = null;
    datasetProjectId.value = createForm.value.project_id;
    void loadBatches();
    void loadRequirements();
    void loadFunctionalCases();
    void loadApiCases();
    void loadDatasets();
    void loadDocuments();
    void loadTestpoints();
  },
);

async function submitCreate(executeAfter = false) {
  if (!createForm.value.project_id) {
    ElMessage.warning("请选择项目");
    return;
  }
  if (createForm.value.source_type === "dataset" && !createForm.value.dataset_id) {
    ElMessage.warning("请选择金标数据集");
    return;
  }
  const metrics: Record<string, boolean> = {};
  const available = metricsFor(createForm.value.target_type);
  for (const code of available) {
    metrics[code] = createForm.value.metrics_list.includes(code);
  }
  if (createForm.value.source_type === "dataset") {
    metrics.reference_match = createForm.value.metrics_list.includes("reference_match");
  }
  creating.value = true;
  try {
    const run = await createEvaluationRun({
      project_id: createForm.value.project_id,
      target_type: createForm.value.target_type,
      source_type: createForm.value.source_type,
      source_ref:
        createForm.value.source_type === "generation_batch"
          ? createForm.value.batch_id
            ? `generation_batch:${createForm.value.batch_id}`
            : undefined
          : createForm.value.source_type === "dataset"
            ? `dataset:${createForm.value.dataset_id}`
            : createForm.value.source_ref || undefined,
      case_ids: createForm.value.case_ids,
      metrics,
      judge: { enabled: createForm.value.judge_enabled },
      name: createForm.value.name,
    });
    ElMessage.success(`任务已创建：${run.total_samples} 条样本${executeAfter ? "，开始执行" : ""}`);
    createVisible.value = false;
    projectId.value = createForm.value.project_id;
    if (executeAfter) {
      await execute(run);
    }
    await loadRuns();
  } finally {
    creating.value = false;
  }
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

async function openRun(row: EvaluationRunSummary) {
  currentRun.value = await getEvaluationReport(row.id);
  issueDistribution.value = (currentRun.value as any).issue_distribution || {};
  activeTab.value = "report";
  await loadSamples();
}

async function loadSamples() {
  if (!currentRun.value) return;
  const page = await listEvaluationSamples(currentRun.value.id, {
    overall_status: sampleFilter.value || undefined,
    page: samplePage.value,
    size: sampleSize.value,
  });
  samples.value = page.items;
  sampleTotal.value = page.total;
}

function openSample(row: EvaluationSample) {
  currentSample.value = row;
  reviewForm.value = { human_review_status: row.human_review_status || "approved", note: row.human_review_note || "" };
  sampleVisible.value = true;
}

const judgeFindings = computed(() => {
  const judge = currentSample.value?.judge_results;
  if (!judge || judge.status !== "ok") return [];
  return judge.findings || [];
});

async function submitReview() {
  if (!currentSample.value || !currentRun.value) return;
  await reviewEvaluationSample(currentRun.value.id, currentSample.value.id, reviewForm.value);
  ElMessage.success("复核已保存");
  sampleVisible.value = false;
  await loadSamples();
}

// ---------------- docs/17 阶段三：金标数据集

const datasetProjectId = ref<number | null>(null);
const datasets = ref<any[]>([]);
const datasetsLoading = ref(false);
const createDatasetVisible = ref(false);
const creatingDataset = ref(false);
const datasetVisible = ref(false);
const currentDataset = ref<Record<string, any> | null>(null);
const datasetCaseOptions = ref<any[]>([]);
const datasetForm = ref<any>({
  project_id: null,
  target_type: "functional_testcase",
  case_ids: [],
  name: "",
});

// P1-03：评测创建时只提供与当前评测类型一致的数据集（后端仍会强校验项目/类型）
const datasetRunOptions = computed(() =>
  datasets.value.filter((item) => item.target_type === createForm.value.target_type),
);

watch(
  () => createForm.value.target_type,
  () => {
    if (createForm.value.source_type === "dataset") {
      const match = datasetRunOptions.value.some((item) => item.id === createForm.value.dataset_id);
      if (createForm.value.dataset_id && !match) createForm.value.dataset_id = null;
    }
  },
);

async function loadDatasetCases() {
  if (!datasetForm.value.project_id) {
    datasetCaseOptions.value = [];
    return;
  }
  const page = await listTestcases({
    project_id: datasetForm.value.project_id,
    case_type: datasetForm.value.target_type === "api_testcase" ? "api" : "functional",
    // P1-02：金标候选只展示已审核通过、未失效的用例（后端仍会强校验）
    status: "approved",
    stale: false,
    page: 1,
    size: 500,
  });
  datasetCaseOptions.value = page.items;
}

function gotoCreateRun() {
  activeTab.value = "tasks";
  openCreate();
}

function openCreateDataset() {
  datasetForm.value = { project_id: datasetProjectId.value, target_type: "functional_testcase", case_ids: [], name: "" };
  createDatasetVisible.value = true;
  loadDatasetCases();
}

async function submitCreateDataset() {
  if (!datasetForm.value.project_id || datasetForm.value.case_ids.length === 0) {
    ElMessage.warning("请选择项目与至少一条用例");
    return;
  }
  creatingDataset.value = true;
  try {
    await createEvaluationDataset({
      project_id: datasetForm.value.project_id,
      target_type: datasetForm.value.target_type,
      case_ids: datasetForm.value.case_ids,
      name: datasetForm.value.name,
    });
    ElMessage.success("金标数据集已创建（人工确认用例已快照为参考基准）");
    createDatasetVisible.value = false;
    await loadDatasets();
  } finally {
    creatingDataset.value = false;
  }
}

async function openDataset(row: Record<string, any>) {
  currentDataset.value = await getEvaluationDataset(row.id);
  datasetVisible.value = true;
}

watch(projectId, () => {
  runsPage.value = 1;
  void loadRuns();
  void loadSamplingPlan();
  void loadSamplingRuns();
  void loadRegressions();
});
watch(sampleFilter, () => {
  samplePage.value = 1;
  void loadSamples();
});
watch(
  () => createForm.value.target_type,
  (type) => {
    createForm.value.metrics_list = [...metricsFor(type)];
    const sources: Record<string, string[]> = {
      requirement: ["document", "manual_selection"],
      testpoint: ["requirement", "document", "generation_batch", "manual_selection"],
      functional_testcase: ["generation_batch", "requirement", "manual_selection", "dataset"],
      api_testcase: ["requirement", "manual_selection", "dataset"],
    };
    if (!sources[type].includes(createForm.value.source_type)) {
      createForm.value.source_type = type === "requirement" ? "document" : type === "testpoint" ? "requirement" : "generation_batch";
    }
    createForm.value.metrics_list = createForm.value.metrics_list.filter((code) => code !== "reference_match");
  },
);
watch(
  () => createForm.value.source_type,
  (source) => {
    if (source === "dataset" && !createForm.value.metrics_list.includes("reference_match")) {
      createForm.value.metrics_list = [...createForm.value.metrics_list, "reference_match"];
    }
  },
);
watch(
  () => datasetForm.value.target_type,
  () => void loadDatasetCases(),
);
watch(
  () => datasetForm.value.project_id,
  () => void loadDatasetCases(),
);

onMounted(async () => {
  await loadProjects();
  datasetProjectId.value = projectId.value;
  await loadRuns();
  await loadDatasets();
  void loadSamplingPlan();
  void loadSamplingRuns();
  void loadRegressions();
});

onUnmounted(() => {
  stopPolling();
});
</script>
