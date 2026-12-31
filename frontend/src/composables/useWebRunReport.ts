import { computed, onUnmounted, ref, shallowRef } from "vue";
import {
  analyzeE2eFailure, e2eRunArtifacts, e2eRunStatus, e2eRunSteps, getE2eRun,
  type E2EAnalysis, type E2EArtifact, type E2ERunDetail, type E2EStepResult,
} from "@/api/e2e";
import { ElMessage } from "element-plus";

const active = new Set(["queued", "preparing", "running"]);
export const isActive = (status: string) => active.has(status);

interface ReportTarget {
  id: number;
  // undefined 为全部项目，null 表示明确限定未归属。
  project?: number | null;
}

const mismatch = "报告、项目或执行编号不一致，暂不展示步骤。";

export function useWebRunReport(onFinished: () => void) {
  const target = shallowRef<ReportTarget>();
  const detail = shallowRef<E2ERunDetail>();
  const detailVisible = computed(() => !!target.value);
  const stepsLoading = ref(false);
  const detailError = ref("");
  const reconnecting = ref(false);
  const stepItems = shallowRef<E2EStepResult[]>([]);
  const artifactItems = shallowRef<E2EArtifact[]>([]);
  const analysis = shallowRef<E2EAnalysis | null>(null);
  const analyzing = ref(false);
  let timer: ReturnType<typeof setTimeout> | undefined;
  let request: AbortController | undefined;

  function closeReport() {
    clearTimeout(timer);
    request?.abort();
    target.value = undefined;
  }
  onUnmounted(closeReport);

  async function readReport(next: ReportTarget) {
    closeReport();
    target.value = next;
    detail.value = undefined;
    stepItems.value = [];
    artifactItems.value = [];
    detailError.value = "";
    reconnecting.value = false;
    analyzing.value = false;
    analysis.value = null;
    stepsLoading.value = true;
    request = new AbortController();
    const signal = request.signal;
    const config = { silent: true, signal, timeout: 15000 };
    const { id } = next;
    let failures = 0;

    async function poll() {
      const run = detail.value;
      if (signal.aborted || !run) return;
      try {
        const result = await e2eRunStatus(id, config);
        if (signal.aborted) return;
        reconnecting.value = false;
        if (result.run_id !== id || result.progress.total !== run.total_count) {
          detailError.value = mismatch;
          return;
        }
        if (!isActive(result.status)) {
          await load(run.project_id, result.status);
          return;
        }
        const completed = result.progress.completed;
        if (!Number.isSafeInteger(completed) || completed < 0 || completed > run.total_count) {
          detailError.value = "场景进度与执行计划不一致，请重新加载报告。";
          return;
        }
        detail.value = { ...run, status: result.status, completed };
        failures = 0;
      } catch {
        if (signal.aborted) return;
        if (++failures >= 3) {
          reconnecting.value = false;
          detailError.value = "进度更新已暂停。任务可能仍在执行，请重新加载报告。";
          return;
        }
        reconnecting.value = true;
      }
      timer = setTimeout(poll, 2000);
    }

    async function load(project?: number | null, terminal?: string) {
      stepsLoading.value = true;
      try {
        const run = await getE2eRun(id, config);
        if (signal.aborted) return;
        if (run.id !== id || (project !== undefined && project !== run.project_id)
            || (terminal && terminal !== run.status)) {
          detailError.value = mismatch;
          return;
        }
        detail.value = run;
        if (isActive(run.status)) {
          timer = setTimeout(poll, 2000);
          return;
        }
        if (terminal) onFinished();
        // 结束状态与最终结果一起提交。先确认终态，再读证据，防止拼入运行中的空步骤。
        const [steps, artifacts] = await Promise.all([e2eRunSteps(id, config), e2eRunArtifacts(id, config)]);
        if (signal.aborted) return;
        if (steps.run_id !== id || artifacts.run_id !== id) {
          detailError.value = mismatch;
          return;
        }
        stepItems.value = steps.items;
        artifactItems.value = artifacts.items;
        analysis.value = run.analysis as unknown as E2EAnalysis | null;
      } catch (error: any) {
        if (signal.aborted) return;
        if (!detail.value && error?.response?.status === 404) {
          closeReport();
          ElMessage.info("未找到这次执行，请从记录列表重新选择。");
          return;
        }
        detailError.value = "执行证据加载不完整，请重新加载报告。";
      } finally {
        if (!signal.aborted) stepsLoading.value = false;
      }
    }
    await load(next.project);
  }

  async function analyze() {
    const run = detail.value;
    if (!run || analyzing.value || detailError.value || stepsLoading.value) return;
    analyzing.value = true;
    try {
      const result = await analyzeE2eFailure(run.id);
      if (detail.value !== run || !detailVisible.value || result.run_id !== run.id) return;
      analysis.value = result.analysis;
      if (result.degraded) {
        ElMessage.info("AI 分析暂不可用，已显示本机排查建议");
      }
    } catch {
      /* 已由全局拦截器提示 */
    } finally {
      if (detail.value === run) analyzing.value = false;
    }
  }

  const retrySource = computed(() => {
    const run = detail.value;
    if (run?.trigger_type !== "retry") return;
    const {retry_of_run_id: parent, retry_root_run_id: root} = run.config_snapshot;
    const valid = (id: unknown): id is number => typeof id === "number" && Number.isSafeInteger(id) && id > 0;
    if (!valid(parent) || parent >= run.id) return;
    return { parent, root: valid(root) && root < parent ? root : undefined };
  });

  return {
    target, detailVisible, detail, stepsLoading, detailError, reconnecting, stepItems, artifactItems,
    analysis, analyzing, analyze, readReport, closeReport, retrySource,
  };
}
